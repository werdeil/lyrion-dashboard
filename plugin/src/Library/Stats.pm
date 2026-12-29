package Plugins::LyrionDashboard::Library::Stats;

use strict;
use warnings;

use DBI;
use JSON::XS ();
use Time::HiRes ();

use Slim::Utils::Log;

use constant TARGET_SECONDS => 0.008;
use constant FIRST_ROWS     => 200;
use constant MIN_ROWS       => 50;
use constant MAX_ROWS       => 4000;

use constant RECENT_KEPT => 200;

use constant ROLE_ARTIST      => 1;
use constant ROLE_ALBUMARTIST => 5;

# The windows the plays are counted over, shortest first, each from a local midnight.
my @VELOCITIES = qw(velocity_today velocity_30d velocity_1year);

my $log = logger('plugin.lyriondashboard');

my $historyState = '';

=head2 new( %args )

One computation of the library statistics, run by calling step() until it returns false.
Takes dbh (Lyrion's handle), source (table holding the play counts), apc (boolean) and
history (path of Alternative Play Count's play history). No statement stays open between two
steps, so a step never pins Lyrion's write-ahead log.

=cut

sub new {
	my ($class, %args) = @_;

	my ($midnight, $day30, $year1, $calendar, $today) = $args{dbh}->selectrow_array(q{
		SELECT CAST(strftime('%s', 'now', 'localtime', 'start of day', 'utc') AS INTEGER),
		       CAST(strftime('%s', 'now', 'localtime', 'start of day', '-30 days', 'utc') AS INTEGER),
		       CAST(strftime('%s', 'now', 'localtime', 'start of day', '-1 year', 'utc') AS INTEGER),
		       CAST(strftime('%s', 'now', 'localtime', 'start of day', '-364 days', 'utc') AS INTEGER),
		       date('now', 'localtime')
	});

	return bless {
		dbh      => $args{dbh},
		source   => $args{source},
		apc      => $args{apc},
		path     => $args{history},
		starts   => [$midnight, $day30, $year1],
		calendar => $calendar,
		today    => $today,
		phases   => [($args{apc} ? '_history' : ()), qw(_tracks _contributors _ratings _albums _totals)],
		last     => 0,
		rows     => FIRST_ROWS,
		count    => { map { $_ => 0 } qw(songs played plays skips once few many lyrics) },
		velocity => [(0) x @VELOCITIES],
		bits     => { map { $_ => '' } qw(
			trackPlayed trackUnplayed albumPlayed albumUnplayed albumLast
			artistSeen artistPlayed artistUnplayed anySeen anyPlayed anyUnplayed rated
		) },
		recent   => [],
	}, $class;
}

=head2 step()

Runs one bounded slice, sized so that it lasts about TARGET_SECONDS on this machine.
Returns true while there is more to do. Dies on a database error.

=cut

sub step {
	my ($self) = @_;

	my $phase   = $self->{phases}[0] or return 0;
	my $started = Time::HiRes::time();
	my $more    = $self->$phase;
	my $elapsed = Time::HiRes::time() - $started;

	if ($more) {
		my $factor = $elapsed > 0 ? TARGET_SECONDS / $elapsed : 2;
		$factor = $factor > 2 ? 2 : $factor < 0.25 ? 0.25 : $factor;
		my $rows = int($self->{rows} * $factor);
		$self->{rows} = $rows < MIN_ROWS ? MIN_ROWS : $rows > MAX_ROWS ? MAX_ROWS : $rows;
	}
	else {
		shift @{ $self->{phases} };
		$self->{last} = 0;
		$self->{rows} = FIRST_ROWS;
	}
	return scalar @{ $self->{phases} };
}

# The statistics, once step() has returned false.
sub result { return $_[0]{result} }

# [[artwork, last play], ...], newest first, one entry per cover.
sub recent { return $_[0]{recent} }

# Upper bound of the next window of ids; the bound, not a LIMIT on the join, keeps duplicate play count rows together.
sub _bound {
	my ($self, $table) = @_;

	my $sth = $self->{dbh}->prepare_cached(
		"SELECT MAX(id) FROM (SELECT id FROM $table WHERE id > ? ORDER BY id LIMIT CAST(? AS INTEGER))"
	);
	return $self->{dbh}->selectrow_array($sth, undef, $self->{last}, $self->{rows});
}

sub _rows {
	my ($self, $sql, @bind) = @_;
	return $self->{dbh}->selectall_arrayref($self->{dbh}->prepare_cached($sql), undef, @bind);
}

sub _tracks {
	my ($self) = @_;

	my $high = $self->_bound('tracks');
	return 0 if !defined $high;

	my $skips = $self->{apc} ? 'apc.skipcount' : '0';

	# The unary plus keeps SQLite on the id range instead of the index on audio.
	my $rows = $self->_rows(qq{
		SELECT t.id, t.album, t.lyrics IS NOT NULL, apc.playcount, $skips, apc.lastplayed
		FROM tracks t LEFT JOIN $self->{source} apc ON apc.urlmd5 = t.urlmd5
		WHERE t.id > ? AND t.id <= ? AND +t.audio = 1
		ORDER BY t.id
	}, $self->{last}, $high);

	my ($count, $bits, $velocity) = @$self{qw(count bits velocity)};
	my $windows = $self->_playWindows;
	my $previous = 0;

	for my $row (@$rows) {
		my ($id, $album, $lyrics, $plays, $skips, $last) = @$row;

		$count->{lyrics}++ if $lyrics && $id != $previous;
		$previous = $id;
		$count->{songs}++;
		$count->{skips} += $skips if $skips && $skips > 0;

		my $slot = defined $album ? $album + 1 : 0;
		if (!$plays || $plays <= 0) {
			vec($bits->{trackUnplayed}, $id, 1) = 1;
			vec($bits->{albumUnplayed}, $slot, 1) = 1;
			next;
		}

		vec($bits->{trackPlayed}, $id, 1) = 1;
		vec($bits->{albumPlayed}, $slot, 1) = 1;
		$count->{played}++;
		$count->{plays} += $plays;
		$count->{ $plays == 1 ? 'once' : $plays < 5 ? 'few' : 'many' }++;

		next if !defined $last || $last < 0;
		vec($bits->{albumLast}, $slot, 32) = $last + 1 if $last >= vec($bits->{albumLast}, $slot, 32);
		for my $window (@$windows) {
			my ($index, $from, $to) = @$window;
			$velocity->[$index]++ if $last >= $from && (!defined $to || $last < $to);
		}
	}

	$self->{last} = $high;
	return 1;
}

# The stretches of time where tracks are counted by their last play: whole windows without a history, else what precedes it.
sub _playWindows {
	my ($self) = @_;

	my $history = $self->{history};
	my $first   = $history ? $history->{first} : undef;
	return [
		map { [$_, $self->{starts}[$_], $first] }
		grep { !$history || $self->_precedesHistory($_) } 0 .. $#VELOCITIES
	];
}

sub _precedesHistory {
	my ($self, $index) = @_;
	my $first = $self->{history}{first};
	return !defined $first || $first > $self->{starts}[$index];
}

sub _contributors {
	my ($self) = @_;

	my $rows = $self->_rows(q{
		SELECT rowid, contributor, role, track FROM contributor_track
		WHERE rowid > ? ORDER BY rowid LIMIT CAST(? AS INTEGER)
	}, $self->{last}, $self->{rows});
	return 0 if !@$rows;

	my $bits = $self->{bits};
	for my $row (@$rows) {
		my (undef, $contributor, $role, $track) = @$row;
		next if !defined $contributor || !defined $track || !defined $role;
		next if $role != ROLE_ARTIST && $role != ROLE_ALBUMARTIST;

		my $played   = vec($bits->{trackPlayed}, $track, 1);
		my $unplayed = vec($bits->{trackUnplayed}, $track, 1);
		for my $kind ('any', $role == ROLE_ALBUMARTIST ? 'artist' : ()) {
			vec($bits->{"${kind}Seen"}, $contributor, 1) = 1;
			vec($bits->{"${kind}Played"}, $contributor, 1) = 1 if $played;
			vec($bits->{"${kind}Unplayed"}, $contributor, 1) = 1 if $unplayed;
		}
	}

	$self->{last} = $rows->[-1][0];
	return 1;
}

sub _ratings {
	my ($self) = @_;

	my $high = $self->_bound('persistentdb.tracks_persistent');
	return 0 if !defined $high;

	# "t.url = tp.url" compares without case, as the left column does; the join order keeps it on the index of tracks.
	my $rows = $self->_rows(q{
		SELECT t.id FROM persistentdb.tracks_persistent tp CROSS JOIN tracks t ON t.url = tp.url
		WHERE tp.id > ? AND tp.id <= ? AND +tp.rating > 0 AND +t.audio = 1
	}, $self->{last}, $high);
	vec($self->{bits}{rated}, $_->[0], 1) = 1 for @$rows;

	$self->{last} = $high;
	return 1;
}

sub _albums {
	my ($self) = @_;

	my $rows = $self->_rows(q{
		SELECT id, artwork FROM albums WHERE id > ? ORDER BY id LIMIT CAST(? AS INTEGER)
	}, $self->{last}, $self->{rows});
	return 0 if !@$rows;

	my @played;
	for my $row (@$rows) {
		my ($id, $artwork) = @$row;
		my $last = vec($self->{bits}{albumLast}, $id + 1, 32);
		push @played, [$artwork, $last - 1] if $last && defined $artwork;
	}
	$self->{recent} = latest(RECENT_KEPT, $self->{recent}, \@played);

	$self->{last} = $rows->[-1][0];
	return 1;
}

=head2 latest( $limit, @lists )

Merges lists of [artwork, last play] into one of at most $limit entries: newest first, each
cover once with its latest play.

=cut

sub latest {
	my ($limit, @lists) = @_;

	my %last;
	for my $entry (map { @$_ } @lists) {
		my ($artwork, $played) = @$entry;
		$last{$artwork} = $played if !defined $last{$artwork} || $played > $last{$artwork};
	}
	my @covers = sort { $last{$b} <=> $last{$a} || $b cmp $a } keys %last;
	splice @covers, $limit if @covers > $limit;
	return [map { [$_, $last{$_}] } @covers];
}

# A failure here only loses the history: the velocity then counts tracks.
sub _history {
	my ($self) = @_;

	my ($more, $state);
	if (!$self->{path} || !-f $self->{path}) {
		$state = 'not found';
	}
	else {
		$more = eval { $self->_readHistory };
		if ($@) {
			$state = "unreadable ($@)";
			delete $self->{history};
		}
		elsif (!$more) {
			$state = 'read';
		}
	}
	return 1 if $more;

	if (my $dbh = delete $self->{historyDbh}) {
		eval { $dbh->disconnect };
	}
	if ($state ne $historyState) {
		$historyState = $state;
		main::INFOLOG && $log->is_info && $log->info(sprintf 'Alternative Play Count play history %s: velocity counts %s',
			$state, $self->{history} ? 'plays' : 'tracks by their last play');
	}
	return 0;
}

sub _readHistory {
	my ($self) = @_;

	my $history = $self->{history};
	if (!$history) {
		my $dbh = $self->{historyDbh} = _openHistory($self->{path});
		my ($first, $start) = $dbh->selectrow_array(
			q{SELECT MIN(played), date(MIN(played), 'unixepoch', 'localtime') FROM play_history}
		);
		$self->{history} = { first => $first, start => $start, plays => [(0) x @VELOCITIES], days => {} };
		$self->{last} = $self->{starts}[-1] - 1;
		return defined $first;
	}

	my $dbh = $self->{historyDbh};
	my ($high) = $dbh->selectrow_array($dbh->prepare_cached(q{
		SELECT MAX(played) FROM (
			SELECT played FROM play_history WHERE played > ? ORDER BY played LIMIT CAST(? AS INTEGER)
		)
	}), undef, $self->{last}, $self->{rows});
	return 0 if !defined $high;

	my $rows = $dbh->selectall_arrayref($dbh->prepare_cached(q{
		SELECT date(played, 'unixepoch', 'localtime'), SUM(played >= ?), SUM(played >= ?), SUM(played >= ?), COUNT(*)
		FROM play_history WHERE played > ? AND played <= ? GROUP BY 1
	}), undef, $self->{calendar}, @{ $self->{starts} }[0, 1], $self->{last}, $high);
	for my $row (@$rows) {
		my ($day, $calendar, @plays) = @$row;
		$history->{plays}[$_] += $plays[$_] for 0 .. $#VELOCITIES;
		$history->{days}{$day} += $calendar if $calendar;
	}

	$self->{last} = $high;
	return 1;
}

# Read-only where DBD::SQLite knows how; its default wait on a locked file is 30 seconds.
sub _openHistory {
	my ($path) = @_;

	my $flags = eval { DBD::SQLite::OPEN_READONLY() };
	my $dbh = DBI->connect("dbi:SQLite:dbname=$path", '', '', {
		RaiseError => 1,
		PrintError => 0,
		(defined $flags ? (sqlite_open_flags => $flags) : ()),
	});
	$dbh->func(50, 'busy_timeout');
	return $dbh;
}

sub _percent {
	my ($part, $total) = @_;
	return $total ? 0 + sprintf('%.1f', $part * 100 / $total) : 0;
}

# Every group holds a played track, an unplayed one, or both.
sub _groups {
	my ($self, $kind) = @_;

	my ($played, $unplayed) = @{ $self->{bits} }{ "${kind}Played", "${kind}Unplayed" };
	my $both = _ones($played & $unplayed);
	return (_ones($played) - $both, $both, _ones($unplayed) - $both);
}

sub _ones { return unpack '%32b*', $_[0] }

sub _totals {
	my ($self) = @_;

	my ($albums) = $self->{dbh}->selectrow_array('SELECT COUNT(*) FROM albums');
	my ($genres) = $self->{dbh}->selectrow_array('SELECT COUNT(*) FROM genres');

	my ($count, $bits, $history) = @$self{qw(count bits history)};
	my ($albumsFull, $albumsPart, $albumsNone)    = $self->_groups('album');
	my ($artistsFull, $artistsPart, $artistsNone) = $self->_groups('artist');
	my ($anyFull, $anyPart, $anyNone)             = $self->_groups('any');

	my %stats = (
		albums_total      => $albums + 0,
		albums_played     => $albumsFull,
		albums_not_fully  => $albumsPart,
		albums_never      => $albumsNone,
		albums_non_played => $albumsPart + $albumsNone,

		songs_total           => $count->{songs},
		songs_played_apc      => $count->{played},
		songs_unplayed_apc    => $count->{songs} - $count->{played},
		songs_total_plays_apc => $count->{plays},
		songs_total_skips_apc => $count->{skips},
		songs_played_once     => $count->{once},
		songs_played_2_4      => $count->{few},
		songs_played_5_plus   => $count->{many},
		apc_available         => $self->{apc} ? JSON::XS::true : JSON::XS::false,

		artists_total      => _ones($bits->{artistSeen}),
		artists_played     => $artistsFull,
		artists_unplayed   => $artistsNone,
		artists_partial    => $artistsPart,
		artists_non_played => $artistsNone + $artistsPart,

		track_artists_total            => _ones($bits->{anySeen}),
		track_artists_fully_played     => $anyFull,
		track_artists_unplayed         => $anyNone,
		track_artists_partially_played => $anyPart,
		track_artists_non_played       => $anyNone + $anyPart,

		genres            => $genres + 0,
		rated_songs       => _ones($bits->{rated}),
		songs_with_lyrics => $count->{lyrics},

		listening_calendar => $history
			? { today => $self->{today}, start => $history->{start}, days => $history->{days} }
			: undef,
	);

	for my $index (0 .. $#VELOCITIES) {
		$stats{ $VELOCITIES[$index] } = $self->{velocity}[$index] + ($history ? $history->{plays}[$index] : 0);
		$stats{"$VELOCITIES[$index]_partial"} =
			$history && $self->_precedesHistory($index) ? JSON::XS::true : JSON::XS::false;
	}

	for my $share (
		[albums_total        => qw(albums_played albums_not_fully albums_never albums_non_played)],
		[artists_total       => qw(artists_played artists_partial artists_unplayed artists_non_played)],
		[track_artists_total => qw(track_artists_fully_played track_artists_partially_played
			track_artists_unplayed track_artists_non_played)],
		[songs_total         => qw(songs_unplayed_apc songs_played_once songs_played_2_4 songs_played_5_plus
			rated_songs songs_with_lyrics)],
	) {
		my ($total, @parts) = @$share;
		$stats{"${_}_pct"} = _percent($stats{$_}, $stats{$total}) for @parts;
	}
	$stats{songs_played_pct} = _percent($count->{played}, $count->{songs});

	$self->{result} = \%stats;
	return 0;
}

1;

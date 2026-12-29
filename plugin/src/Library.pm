package Plugins::LyrionDashboard::Library;

use strict;
use warnings;

use File::Spec::Functions qw(catfile);
use POSIX qw(strftime);
use Time::HiRes ();

use Slim::Control::Request;
use Slim::Music::Import;
use Slim::Schema;
use Slim::Utils::Log;
use Slim::Utils::OSDetect;
use Slim::Utils::Prefs;
use Slim::Utils::Timers;

use Plugins::LyrionDashboard::Library::Stats;

use constant WARM_UP_DELAY  => 10;
use constant WATCH_INTERVAL => 30;

# Seconds between two computations: while a page is open, otherwise, and on a half-scanned library.
use constant VIEWED_FOR      => 180;
use constant VIEWED_SPACING  => 60;
use constant IDLE_SPACING    => 600;
use constant PARTIAL_SPACING => 600;

use constant MAX_RESTARTS => 3;

# Alternative Play Count dates a play at a fraction of the track, after Lyrion's own date.
use constant RECENT_OVERLAP     => 3600;
use constant RECENT_SCAN_ROWS   => 2000;
use constant RECENT_SCAN_BUDGET => 0.015;

my $log   = logger('plugin.lyriondashboard');
my $prefs = preferences('plugin.lyriondashboard');

my $cache;
my $job;
my @waiting;
my $lastStart = 0;
my $lastViewed = 0;
my $sourceState = '';

sub init {
	Slim::Control::Request::subscribe(\&_rescanned, [['rescan'], ['done']]);
	Slim::Utils::Timers::setTimer(undef, Time::HiRes::time() + WARM_UP_DELAY, \&_watch);
	return;
}

sub shutdown {
	Slim::Control::Request::unsubscribe(\&_rescanned);
	Slim::Utils::Timers::killTimers(undef, \&_watch);
	Slim::Utils::Timers::killTimers(undef, \&_slice);
	undef $job;
	_answer(undef);
	return;
}

=head2 trackLyrics( $class, $id )

The lyrics stored in the library for a track id, as a character string, or undef.

=cut

sub trackLyrics {
	my ($class, $id) = @_;

	return if !$id || $id !~ /^[0-9]{1,18}\z/;
	my $dbh = _dbh() or return;
	my ($lyrics) = eval { $dbh->selectrow_array('SELECT lyrics FROM tracks WHERE id = ?', undef, $id) };
	$log->error("cannot read the lyrics of track $id: $@") if $@;
	return if !defined $lyrics || !length $lyrics;

	utf8::decode($lyrics) if !utf8::is_utf8($lyrics);
	return $lyrics;
}

=head2 trackStats( $class, $id )

Play figures of one library track, or undef when it is not a local file of the library:
track_id, playcount, skipcount, lastplayed and added (unix seconds or undef), now.

=cut

sub trackStats {
	my ($class, $id) = @_;

	my $dbh = _dbh() or return;
	my $row = eval {
		my ($source, $apc) = _source($dbh);
		my $skips = $apc ? 'COALESCE(apc.skipcount, 0)' : '0';
		$dbh->selectrow_arrayref(qq{
			SELECT COALESCE(apc.playcount, 0), $skips, apc.lastplayed, COALESCE(tp.added, t.added_time)
			FROM tracks t
			LEFT JOIN $source apc ON apc.urlmd5 = t.urlmd5
			LEFT JOIN persistentdb.tracks_persistent tp ON tp.urlmd5 = t.urlmd5
			WHERE t.id = ? AND +t.audio = 1 AND t.url LIKE 'file:%'
		}, undef, $id);
	};
	$log->error("cannot read the play figures of track $id: $@") if $@;
	return if !$row;

	my ($plays, $skips, $last, $added) = @$row;
	return {
		track_id   => $id + 0,
		playcount  => $plays + 0,
		skipcount  => $skips + 0,
		lastplayed => $plays != 0 && defined $last ? $last + 0 : undef,
		added      => $added ? $added + 0 : undef,
		now        => int time,
	};
}

=head2 randomCovers( $class, $limit )

Cover ids of random albums that have artwork.

=cut

sub randomCovers {
	my ($class, $limit) = @_;

	my $dbh = _dbh() or return [];
	my $covers = eval {
		$dbh->selectcol_arrayref(
			'SELECT DISTINCT artwork FROM albums WHERE artwork IS NOT NULL ORDER BY RANDOM() LIMIT CAST(? AS INTEGER)',
			undef, $limit
		);
	};
	$log->error("cannot read the album covers: $@") if $@;
	return $covers || [];
}

=head2 recentCovers( $class, $limit )

Cover ids of the most recently played albums, newest first, one per album, at most 200.

The list the statistics left behind, plus the plays since. Before the first computation it is
drawn from the tracks Lyrion played last, a close approximation with Alternative Play Count.

=cut

sub recentCovers {
	my ($class, $limit) = @_;

	$lastViewed = time;
	my $dbh = _dbh() or return [];
	my $covers = eval { _recent($dbh, $limit) };
	$log->error("cannot read the recent plays: $@") if $@;
	_refresh(VIEWED_SPACING);
	return $covers || [];
}

sub _recent {
	my ($dbh, $limit) = @_;

	my ($source, $apc) = _source($dbh);
	my $known = $cache && $cache->{apc} == $apc ? $cache->{recent} : undef;
	my $since = $known ? $cache->{started} - RECENT_OVERLAP : 0;

	my $played = $dbh->prepare_cached(q{
		SELECT urlmd5 FROM persistentdb.tracks_persistent
		WHERE lastplayed > ? ORDER BY lastplayed DESC LIMIT CAST(? AS INTEGER)
	});
	my $cover = $dbh->prepare_cached(qq{
		SELECT al.artwork, apc.lastplayed
		FROM $source apc
		JOIN tracks t ON t.urlmd5 = apc.urlmd5
		JOIN albums al ON al.id = t.album
		WHERE apc.urlmd5 = ? AND apc.playcount > 0 AND apc.lastplayed IS NOT NULL
		  AND +t.audio = 1 AND al.artwork IS NOT NULL
	});

	my (@fresh, %seen);
	my $deadline = Time::HiRes::time() + RECENT_SCAN_BUDGET;
	$played->execute($since, RECENT_SCAN_ROWS);
	my $read = eval {
		while (my ($md5) = $played->fetchrow_array) {
			my $rows = $dbh->selectall_arrayref($cover, undef, $md5);
			push @fresh, @$rows;
			$seen{ $_->[0] } = 1 for @$rows;
			last if keys %seen > $limit || Time::HiRes::time() > $deadline;
		}
		1;
	};
	my $error = $@;
	$played->finish;
	die $error if !$read;

	my $latest = Plugins::LyrionDashboard::Library::Stats::latest($limit, $known || [], \@fresh);
	return [map { $_->[0] } @$latest];
}

=head2 stats( $class, $cb )

Hands $cb a copy of the library statistics, or undef when they cannot be read. A known result
is given at once and refreshed in the background if anything changed; without one, all callers
share the running computation. $cb is called exactly once.

=cut

sub stats {
	my ($class, $cb) = @_;

	$lastViewed = time;
	if ($cache) {
		_refresh(VIEWED_SPACING);
		return $cb->({ %{ $cache->{stats} } });
	}
	push @waiting, $cb;
	_start() if !$job;
	return;
}

sub _dbh {
	return Slim::Schema::hasLibrary() ? Slim::Schema->dbh : undef;
}

# Name of the table holding the play counts, and whether it is Alternative Play Count's, the only one to tell skips apart.
sub _source {
	my ($dbh) = @_;

	my $state;
	if (($prefs->get('playCountsSource') || '') eq 'lyrion') {
		$state = 'disabled by the settings';
	}
	else {
		my ($found) = $dbh->selectrow_array($dbh->prepare_cached(q{
			SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alternativeplaycount'
			UNION ALL
			SELECT 1 FROM persistentdb.sqlite_master WHERE type = 'table' AND name = 'alternativeplaycount'
		}));
		$state = $found ? 'installed' : 'not installed';
	}

	my $apc = $state eq 'installed' ? 1 : 0;
	if ($state ne $sourceState) {
		$sourceState = $state;
		main::INFOLOG && $log->is_info && $log->info("Alternative Play Count $state: play counts read from "
			. ($apc ? 'alternativeplaycount' : 'tracks_persistent, skips unavailable'));
	}
	return $apc ? ('alternativeplaycount', 1) : ('persistentdb.tracks_persistent', 0);
}

sub _historyPath {
	return catfile(Slim::Utils::Prefs::dir() || Slim::Utils::OSDetect::dirsFor('prefs'), 'apc_external.db');
}

# Changes whenever the statistics may: total_changes sees the writes of this process,
# data_version (SQLite 3.8.6) those of others, and the history is a file of its own.
sub _signature {
	my ($dbh) = @_;

	my $history = _historyPath();
	return join '|', map { defined $_ ? $_ : '' }
		"$dbh",
		($dbh->selectrow_array('SELECT total_changes()'))[0],
		($dbh->selectrow_array('PRAGMA main.data_version'))[0],
		($dbh->selectrow_array('PRAGMA persistentdb.data_version'))[0],
		strftime('%Y-%m-%d %z', localtime time),
		(_source($dbh))[1],
		map { (Time::HiRes::stat($_))[7, 9] } $history, "$history-wal";
}

sub _watch {
	Slim::Utils::Timers::killTimers(undef, \&_watch);
	Slim::Utils::Timers::setTimer(undef, Time::HiRes::time() + WATCH_INTERVAL, \&_watch);
	_refresh(abs(time - $lastViewed) < VIEWED_FOR ? VIEWED_SPACING : IDLE_SPACING);
	return;
}

# Starts a computation if anything changed since the last one, at least $spacing seconds after it.
sub _refresh {
	my ($spacing) = @_;

	my $elapsed = abs(time - $lastStart);
	return if $job || $elapsed < $spacing;

	my $dbh = _dbh() or return;
	if (Slim::Music::Import->stillScanning) {
		return if !$cache || !$cache->{partial} || $elapsed < PARTIAL_SPACING;
	}
	elsif ($cache) {
		my $signature = eval { _signature($dbh) };
		return if defined $signature && $signature eq $cache->{signature};
	}
	_start() if !$job;
	return;
}

sub _rescanned {
	$lastStart = 0;
	if ($cache) {
		$cache->{signature} = '';
		$cache->{recent}    = undef;
	}
	_start() if $job;
	return;
}

sub _start {
	my ($restarts) = @_;

	undef $job;
	$lastStart = time;
	my $dbh = _dbh() or return _finish();

	$job = eval {
		my $signature = _signature($dbh);
		my ($source, $apc) = _source($dbh);
		return {
			dbh       => $dbh,
			signature => $signature,
			apc       => $apc,
			started   => $lastStart,
			partial   => Slim::Music::Import->stillScanning ? 1 : 0,
			restarts  => $restarts || 0,
			slices    => 0,
			busy      => 0,
			longest   => 0,
			stats     => Plugins::LyrionDashboard::Library::Stats->new(
				dbh => $dbh, source => $source, apc => $apc, history => _historyPath(),
			),
		};
	};
	if (!$job) {
		$log->error("cannot start the library statistics: $@");
		return _finish();
	}
	_schedule(0);
	return;
}

# A page waiting for its first figures gets half of the time, a background refresh a quarter.
sub _schedule {
	my ($elapsed) = @_;

	my $idle = @waiting ? $elapsed : 3 * $elapsed;
	my $least = @waiting ? 0.005 : 0.02;
	Slim::Utils::Timers::setTimer(undef, Time::HiRes::time() + ($idle > $least ? $idle : $least), \&_slice, $job);
	return;
}

sub _slice {
	my (undef, $current) = @_;

	return if !$job || $job != $current;

	# stillScanning can itself announce the end of a scan, which replaces the job.
	my $scanning = Slim::Music::Import->stillScanning;
	return if !$job || $job != $current;

	my $dbh = _dbh();
	if (!$dbh || $dbh != $job->{dbh}) {
		return $dbh && $job->{restarts} < MAX_RESTARTS ? _start($job->{restarts} + 1) : _finish();
	}
	if ($scanning && !$job->{partial}) {
		if ($cache) {
			undef $job;
			return;
		}
		$job->{partial} = 1;
	}

	my $started = Time::HiRes::time();
	my $more    = eval { $job->{stats}->step };
	if ($@) {
		$log->error("cannot compute the library statistics: $@");
		return _finish();
	}
	my $elapsed = Time::HiRes::time() - $started;

	$job->{slices}++;
	$job->{busy} += $elapsed;
	$job->{longest} = $elapsed if $elapsed > $job->{longest};

	return $more ? _schedule($elapsed) : _finish($job->{stats});
}

sub _finish {
	my ($done) = @_;

	if ($done) {
		$cache = {
			stats     => $done->result,
			recent    => $done->recent,
			apc       => $job->{apc},
			started   => $job->{started},
			partial   => $job->{partial},
			signature => $job->{partial} ? '' : $job->{signature},
		};
		main::INFOLOG && $log->is_info && $log->info(sprintf 'library stats recomputed in %d ms over %d s, %d slices, longest %d ms',
			$job->{busy} * 1000, time - $job->{started}, $job->{slices}, $job->{longest} * 1000);
	}
	undef $job;
	_answer($cache ? $cache->{stats} : undef);
	return;
}

sub _answer {
	my ($stats) = @_;

	for my $cb (splice @waiting) {
		eval { $cb->($stats ? {%$stats} : undef); 1 } or $log->error("statistics callback failed: $@");
	}
	return;
}

1;

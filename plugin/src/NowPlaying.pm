package Plugins::LyrionDashboard::NowPlaying;

use strict;
use warnings;

use JSON::XS ();
use Time::HiRes ();
use URI::Escape qw(uri_escape_utf8 uri_unescape);

use Slim::Control::Request;
use Slim::Player::Client;
use Slim::Player::Playlist;
use Slim::Player::Source;
use Slim::Utils::Prefs;
use Slim::Web::ImageProxy;

use Plugins::LyrionDashboard::RateLimit;

use constant STATUS_TAGS       => 'tags:aAldiqcKy';
use constant LIBRARY_TRACK_TTL => 30;
use constant REMOTE_TRACK_TTL  => 2;
use constant REMOTE_COVER_SPEC => '512x512_o';

my $prefs       = preferences('plugin.lyriondashboard');
my $serverPrefs = preferences('server');

# Player id -> monotonic time at which its current pause began.
my %pausedSince;

# Player id -> { key, expires, track }, the displayed track's metadata.
my %tracks;

# Shown last on the automatic path, so that it stays put instead of flipping.
my $lastPlayerId;

sub init {
	Slim::Control::Request::subscribe(\&_onPause, [['playlist'], ['pause']]);
	Slim::Control::Request::subscribe(\&_onPlayerChange, [['power', 'client']]);
	Slim::Control::Request::subscribe(\&_onMetadataChange, [['newmetadata', 'playlist', 'rescan']]);
	return;
}

sub shutdown {
	Slim::Control::Request::unsubscribe($_) for \&_onPause, \&_onPlayerChange, \&_onMetadataChange;
	%pausedSince = %tracks = ();
	undef $lastPlayerId;
	return;
}

=head2 active( $class, $selectedId )

State of the player to display, as a hashref the caller owns.

A paused player stays on display for the C<pauseTimeout> pref, in seconds, then
counts as stopped. C<$selectedId> pins a player for as long as it is playing or
paused; otherwise the automatic selection applies and C<selection_active> is
false. C<players> lists every active player, as C<{id, name, paused}>.

=cut

sub active {
	my ($class, $selectedId) = @_;

	my $active  = _activePlayers();
	my @players = map { { id => $_->{id}, name => $_->{name}, paused => _bool($_->{paused}) } } @$active;

	my $chosen;
	($chosen) = grep { $_->{id} eq $selectedId } @$active if defined $selectedId;
	my $pinned = defined $chosen;
	$chosen ||= _autoSelect($active);

	return {
		playing          => JSON::XS::false,
		paused           => JSON::XS::false,
		mode             => 'stop',
		player_name      => undef,
		players          => \@players,
		selection_active => JSON::XS::false,
	} if !$chosen;

	return {
		%{ _describe($chosen) },
		players          => \@players,
		selection_active => _bool($pinned),
	};
}

=head2 remoteCoverLocation( $class, $playerId )

Location of a player's remote artwork, relative to C</dashboard/cover/> and always
on this server; undef when it has none or is no longer active. Without
C<$playerId> the automatic selection applies.

=cut

sub remoteCoverLocation {
	my ($class, $playerId) = @_;

	my $active = _activePlayers();
	my ($chosen) = defined $playerId ? grep { $_->{id} eq $playerId } @$active : _autoSelect($active);
	return if !$chosen;
	my $url    = $chosen->{track}->{artwork_url};
	return if !_filled($url);

	$url = Slim::Web::ImageProxy::proxiedImage($url);
	$url =~ s{^/+}{};

	if ($url =~ m{^imageproxy/(.+)/[^/]*\z}) {
		my $source = $1;
		my $target = uri_unescape($source);
		# ImageProxy redirects these to their own host whatever the size asked for.
		return if $target =~ /\.svg\z/ && !Slim::Web::ImageProxy->getHandlerFor($target);
		# Without a size, ImageProxy redirects to the original host.
		$url = "imageproxy/$source/image_" . REMOTE_COVER_SPEC . '.jpg';
	}
	$url =~ s/([^\x21-\x7e])/uri_escape_utf8($1)/ge;
	return "../../$url";
}

sub _activePlayers {
	my $now     = Plugins::LyrionDashboard::RateLimit::monotonic();
	my $timeout = $prefs->get('pauseTimeout') || 0;
	my (@active, %known);

	for my $client (Slim::Player::Client::clients()) {
		my $id = $client->id;
		$known{$id} = 1;

		my $mode = $client->connected ? Slim::Player::Source::playmode($client) : 'stop';
		my $paused = $mode eq 'pause';
		delete $pausedSince{$id} if !$paused;
		next if $mode eq 'stop';

		my $track = _track($client, $now) || next;
		if ($paused) {
			$pausedSince{$id} = $now if !defined $pausedSince{$id};
			next if $now - $pausedSince{$id} >= $timeout;
		}

		push @active, {
			client => $client,
			id     => $id,
			name   => $client->name,
			mode   => $mode,
			paused => $paused,
			track  => $track,
		};
	}

	delete @pausedSince{ grep { !$known{$_} } keys %pausedSince };
	delete @tracks{ grep { !$known{$_} } keys %tracks };
	return \@active;
}

# Only the automatic path comes here: a pin must not move what other browsers see.
sub _autoSelect {
	my ($active) = @_;

	my $chosen;
	for my $candidates ([grep { !$_->{paused} } @$active], $active) {
		($chosen) = grep { defined $lastPlayerId && $_->{id} eq $lastPlayerId } @$candidates;
		$chosen ||= $candidates->[0];
		last if $chosen;
	}
	$lastPlayerId = $chosen ? $chosen->{id} : undef;
	return $chosen;
}

sub _describe {
	my ($player) = @_;

	my ($client, $track) = @$player{qw(client track)};
	my $song = $client->playingSong;
	my ($artist) = grep { _filled($_) } @$track{qw(trackartist artist albumartist)};
	my ($volume, $muted) = _volume($client);
	my ($disc, $discCount) = _discPosition($track);

	return {
		playing     => _bool(!$player->{paused}),
		paused      => _bool($player->{paused}),
		mode        => $player->{mode},
		time        => $song ? Slim::Player::Source::songTime($client) : undef,
		duration    => ($song && $song->duration ? $song->duration + 0 : $track->{duration}),
		track_id    => $track->{id},
		title       => $track->{title},
		artist      => $artist,
		album       => $track->{album},
		year        => _year($track->{year}),
		disc_title  => _filled($track->{discsubtitle}) ? $track->{discsubtitle} : undef,
		disc        => $disc,
		disc_count  => $discCount,
		coverid     => $track->{coverid},
		artwork_url => $track->{artwork_url},
		volume      => $volume,
		muted       => $muted,
		player_id   => $player->{id},
		player_name => $player->{name},
	};
}

sub _track {
	my ($client, $now) = @_;

	return if !Slim::Player::Playlist::count($client);

	my $key = join '|', Slim::Player::Source::playingSongIndex($client), $client->currentPlaylistUpdateTime || 0;
	my $cached = $tracks{ $client->id };
	return $cached->{track} if $cached && $cached->{key} eq $key && $cached->{expires} > $now;

	my $request = Slim::Control::Request->new($client->id, ['status', '-', 1, STATUS_TAGS]);
	# Lyrion builds plain hashes, not Tie::IxHash ones, for a request it knows as internal.
	$request->source('internal');
	$request->execute;

	my $track = ($request->getResult('playlist_loop') || [])->[0];
	undef $track if $track && !$track->{id};
	$tracks{ $client->id } = {
		key     => $key,
		expires => $now + ($track && $track->{id} > 0 ? LIBRARY_TRACK_TTL : REMOTE_TRACK_TTL),
		track   => $track,
	};
	return $track;
}

sub _onPause {
	my ($request) = @_;

	my $client = $request->client || return;
	my $begins = $request->getParam('_newvalue');
	for my $member ($client->controller->allPlayers) {
		delete $pausedSince{ $member->id } if $begins;
		_notePause($member);
	}
	return;
}

sub _onPlayerChange {
	my ($request) = @_;

	my $client = $request->client;
	return _notePause($client) if $client;

	my $id = $request->clientid;
	delete @$_{$id} for grep { defined $id } \%pausedSince, \%tracks;
	return;
}

sub _notePause {
	my ($client) = @_;

	my $id = $client->id;
	if (!$client->connected || Slim::Player::Source::playmode($client) ne 'pause') {
		delete $pausedSince{$id};
	}
	elsif (!defined $pausedSince{$id}) {
		$pausedSince{$id} = Plugins::LyrionDashboard::RateLimit::monotonic();
	}
	return;
}

sub _onMetadataChange {
	%tracks = ();
	return;
}

# A muted player's volume is stored as its negated level.
sub _volume {
	my ($client) = @_;

	return (undef, JSON::XS::false) if !$client->hasVolumeControl;
	my $level = int($serverPrefs->client($client)->get('volume') || 0);
	my $shown = abs $level;
	return ($shown > 100 ? 100 : $shown, _bool($level < 0));
}

# Lyrion gives an unknown year as 0, and years as strings.
sub _year { return _integer($_[0]) || undef }

# Known only for a numbered disc of an album that has several.
sub _discPosition {
	my ($track) = @_;
	my ($disc, $count) = map { _integer($_) || 0 } @$track{qw(disc disccount)};
	return $disc > 0 && $count > 1 ? ($disc, $count) : (undef, undef);
}

sub _integer {
	my ($value) = @_;
	return defined $value && $value =~ /^\s*([+-]?[0-9]+)\s*\z/ ? $1 + 0 : undef;
}

sub _filled {
	my ($value) = @_;
	return defined $value && $value ne '';
}

sub _bool {
	my ($value) = @_;
	return $value ? JSON::XS::true : JSON::XS::false;
}

1;

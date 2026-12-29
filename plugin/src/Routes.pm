package Plugins::LyrionDashboard::Routes;

use strict;
use warnings;

use Encode qw(decode);
use File::Basename qw(dirname);
use File::Spec::Functions qw(catfile);
use HTTP::Status qw(RC_OK RC_FOUND RC_MOVED_PERMANENTLY RC_NOT_FOUND RC_TOO_MANY_REQUESTS RC_METHOD_NOT_ALLOWED);
use JSON::XS ();
use URI::Escape qw(uri_unescape);

use Slim::Utils::Log;
use Slim::Web::HTTP;
use Slim::Web::Pages;

use Plugins::LyrionDashboard::Library;
use Plugins::LyrionDashboard::Lyrics;
use Plugins::LyrionDashboard::NowPlaying;
use Plugins::LyrionDashboard::Page;
use Plugins::LyrionDashboard::Plugin;
use Plugins::LyrionDashboard::RateLimit;

use constant IMMUTABLE_FOR_A_DAY => 'public, max-age=86400';

my $log  = logger('plugin.lyriondashboard');
my $json = JSON::XS->new->utf8->canonical;

my $staticDir = catfile(dirname(__FILE__), 'static');

my %TYPES = (
	css => 'text/css; charset=utf-8',
	js  => 'application/javascript; charset=utf-8',
	svg => 'image/svg+xml',
);

my $lyricsRate      = Plugins::LyrionDashboard::RateLimit->limiter(10, 60);
my $refreshCooldown = Plugins::LyrionDashboard::RateLimit->cooldown(5);

my %ROUTES = (
	''                   => \&_page,
	'health'             => \&_health,
	'now-playing.json'   => \&_nowPlaying,
	'mosaic-covers.json' => \&_mosaicCovers,
	'recent-covers.json' => \&_recentCovers,
	'stats.json'         => \&_stats,
	'track-stats.json'   => \&_trackStats,
	'lyrics.json'        => \&_lyrics,
	'cover/remote.jpg'   => \&_remoteCover,
);

sub init {
	Slim::Web::Pages->addRawFunction(qr{^/dashboard(?:/|$)}, \&_dispatch);
	return;
}

sub _dispatch {
	my ($httpClient, $response) = @_;

	my $request = $response->request;
	my $path    = $request->uri->path;

	return _send($httpClient, $response, RC_METHOD_NOT_ALLOWED, 'text/plain', '')
		if $request->method !~ /^(?:GET|HEAD)$/;
	return _redirect($httpClient, $response, '/dashboard/', RC_MOVED_PERMANENTLY) if $path eq '/dashboard';

	$path =~ s{^/dashboard/}{};

	my $handler = $ROUTES{$path};
	my @args;
	if (!$handler && $path =~ m{^cover/(-?[0-9a-fA-F]+)\.jpg\z}) {
		($handler, @args) = (\&_cover, $1);
	}
	elsif (!$handler && $path =~ m{^static/((?:lib/)?[A-Za-z0-9_][A-Za-z0-9_.-]*\.(css|js|svg))\z}) {
		($handler, @args) = (\&_static, $1, $2);
	}
	return _notFound($httpClient, $response) if !$handler;

	_guard($httpClient, $response, sub { $handler->($httpClient, $response, _params($request), @args) })->();
	return;
}

# Wraps a handler or an asynchronous callback, which runs outside _dispatch, so a failure still answers.
sub _guard {
	my ($httpClient, $response, $code) = @_;
	return sub {
		my @args = @_;
		eval { $code->(@args); 1 } or do {
			$log->error($response->request->uri->path . " failed: $@");
			_send($httpClient, $response, 500, 'text/plain', 'Internal error');
		};
		return;
	};
}

sub _params {
	my ($request) = @_;

	my %params;
	for my $pair (split /[&;]/, $request->uri->query || '') {
		my ($key, $value) = split /=/, $pair, 2;
		next if !defined $key;
		for ($key, $value) {
			$_ = '' if !defined $_;
			tr/+/ /;
			$_ = decode('UTF-8', uri_unescape($_));
		}
		$params{$key} = $value if !exists $params{$key};
	}
	return \%params;
}

# The client may be gone by the time an asynchronous answer is ready.
sub _send {
	my ($httpClient, $response, $code, $type, $body, $cacheControl) = @_;

	return if !$httpClient || !$httpClient->connected;

	$response->code($code);
	$response->content_type($type);
	$response->content_length(length $body);
	$response->header('Cache-Control'           => $cacheControl || 'no-cache');
	$response->header('Content-Security-Policy' => q{default-src 'self'});
	$response->header('X-Content-Type-Options'  => 'nosniff');
	$response->header('X-Frame-Options'         => 'SAMEORIGIN');
	Slim::Web::HTTP::addHTTPResponse($httpClient, $response, \$body);
	return;
}

sub _json {
	my ($httpClient, $response, $data, $code) = @_;
	return _send($httpClient, $response, $code || RC_OK, 'application/json', $json->encode($data));
}

sub _notFound {
	my ($httpClient, $response) = @_;
	return _send($httpClient, $response, RC_NOT_FOUND, 'text/plain', 'Not found');
}

sub _redirect {
	my ($httpClient, $response, $location, $code, $cacheControl) = @_;
	$response->header('Location' => $location);
	return _send($httpClient, $response, $code || RC_FOUND, 'text/plain', '', $cacheControl);
}

sub _limit {
	my ($value, $default, $max) = @_;
	$value = defined $value && $value =~ /^\s*([+-]?[0-9]{1,9})\s*$/ ? $1 + 0 : $default;
	return $value < 1 ? 1 : $value > $max ? $max : $value;
}

sub _page {
	my ($httpClient, $response) = @_;

	my $language = $response->request->header('Accept-Language');
	Plugins::LyrionDashboard::Library->stats(_guard($httpClient, $response, sub {
		my ($stats) = @_;
		my $html = Plugins::LyrionDashboard::Page->render($language, $stats);
		_send($httpClient, $response, RC_OK, 'text/html; charset=utf-8', $$html);
	}));
	return;
}

sub _health {
	my ($httpClient, $response) = @_;
	return _json($httpClient, $response, {
		status  => 'ok',
		app     => 'lyrion-dashboard',
		version => Plugins::LyrionDashboard::Plugin->version,
	});
}

sub _requestedPlayer {
	my ($params) = @_;
	my $player = $params->{player};
	return defined $player && $player =~ /^[0-9A-Fa-f:.\-]{1,64}\z/ ? $player : undef;
}

sub _nowPlaying {
	my ($httpClient, $response, $params) = @_;

	my $now = Plugins::LyrionDashboard::NowPlaying->active(_requestedPlayer($params));
	# Joined from copies: before Perl 5.36, stringifying a number makes JSON::XS quote it.
	my $key = join '|', map { my $value = $now->{$_}; defined $value ? $value : '' } qw(track_id title artist album);
	if (!defined $params->{known} || $params->{known} ne $key) {
		$now->{lyrics} = Plugins::LyrionDashboard::Library->trackLyrics($now->{track_id});
	}
	return _json($httpClient, $response, $now);
}

sub _cover {
	my ($httpClient, $response, $params, $coverid) = @_;

	my $size = defined $params->{size} && $params->{size} =~ /^\s*([+-]?[0-9]{1,9})\s*$/ ? $1 + 0 : undef;
	$size = $size < 16 ? 16 : $size > 512 ? 512 : $size if defined $size;
	my $name = $size ? "cover_${size}x${size}_o.jpg" : 'cover.jpg';
	return _redirect($httpClient, $response, "../../music/$coverid/$name", RC_FOUND, IMMUTABLE_FOR_A_DAY);
}

sub _remoteCover {
	my ($httpClient, $response, $params) = @_;

	my $location = Plugins::LyrionDashboard::NowPlaying->remoteCoverLocation(_requestedPlayer($params));
	return _notFound($httpClient, $response) if !$location;
	return _redirect($httpClient, $response, $location, RC_FOUND, IMMUTABLE_FOR_A_DAY);
}

sub _mosaicCovers {
	my ($httpClient, $response, $params) = @_;

	my $limit  = _limit($params->{limit}, 24, 200);
	my $covers = Plugins::LyrionDashboard::Library->recentCovers($limit);
	$covers = Plugins::LyrionDashboard::Library->randomCovers($limit) if !@$covers;
	return _json($httpClient, $response, $covers);
}

sub _recentCovers {
	my ($httpClient, $response, $params) = @_;
	my $limit = _limit($params->{limit}, 16, 50);
	return _json($httpClient, $response, Plugins::LyrionDashboard::Library->recentCovers($limit));
}

sub _stats {
	my ($httpClient, $response) = @_;

	Plugins::LyrionDashboard::Library->stats(_guard($httpClient, $response, sub {
		my ($stats) = @_;
		_json($httpClient, $response, $stats || { error => 'stats unavailable' }, $stats ? RC_OK : 503);
	}));
	return;
}

sub _trackStats {
	my ($httpClient, $response, $params) = @_;

	my $id = defined $params->{track_id} ? $params->{track_id} : '';
	return _notFound($httpClient, $response) if $id !~ /^-?[0-9]{1,18}\z/;
	my $stats = Plugins::LyrionDashboard::Library->trackStats($id);
	return $stats ? _json($httpClient, $response, $stats) : _notFound($httpClient, $response);
}

sub _lyrics {
	my ($httpClient, $response, $params) = @_;

	my $peer = $httpClient->peerhost || 'unknown';
	if (!$lyricsRate->allow($peer)) {
		$log->warn("lyrics: rate limit hit by $peer, search refused");
		return _json($httpClient, $response, _throttled(), RC_TOO_MANY_REQUESTS);
	}

	my $force = ($params->{refresh} || '') eq '1';
	my ($held, $retryAfter) = (0, 0);
	if ($force) {
		my $key = join '|', map { defined $params->{$_} ? $params->{$_} : '' } qw(track_id artist title);
		$force      = $refreshCooldown->allow($key);
		$held       = !$force;
		$retryAfter = $refreshCooldown->remaining($key);
		main::INFOLOG && $held && $log->is_info && $log->info(sprintf 'lyrics: refresh held by the cooldown for %.1fs', $retryAfter);
	}

	Plugins::LyrionDashboard::Lyrics->fetch({
		(map { $_ => $params->{$_} } qw(track_id artist title album duration)),
		force => $force,
	}, _guard($httpClient, $response, sub {
		my ($result) = @_;
		my %answer = %$result;
		$answer{throttled}   = JSON::XS::true if $held && !($answer{lyrics} || $answer{synced});
		$answer{retry_after} = 0 + sprintf('%.1f', $retryAfter) if $retryAfter;
		_json($httpClient, $response, \%answer);
	}));
	return;
}

sub _throttled {
	return { lyrics => undef, synced => undef, source => 'none', throttled => JSON::XS::true };
}

sub _static {
	my ($httpClient, $response, $params, $name, $extension) = @_;

	open my $fh, '<:raw', catfile($staticDir, split m{/}, $name) or return _notFound($httpClient, $response);
	my $body = do { local $/ = undef; <$fh> };
	close $fh;
	return _send($httpClient, $response, RC_OK, $TYPES{$extension}, $body);
}

1;

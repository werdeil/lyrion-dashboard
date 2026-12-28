package Plugins::LyrionDashboard::Lyrics;

use strict;
use warnings;

use Time::HiRes qw(time);

use Slim::Utils::Log;
use Slim::Utils::Prefs;

use Plugins::LyrionDashboard::Lyrics::Cache;
use Plugins::LyrionDashboard::Lyrics::LRCLIB;
use Plugins::LyrionDashboard::Lyrics::Match qw(strip truthy);
use Plugins::LyrionDashboard::Lyrics::NetEase;

use constant {
	TTL_HIT       => 24 * 3600,
	TTL_MISS      => 3600,
	MAX_FIELD_LEN => 512,
};

my $log   = logger('plugin.lyriondashboard');
my $prefs = preferences('plugin.lyriondashboard');

# A provider's find($class, \%query, $done) calls $done with one of {found}, {unreachable} or {failed}.
my %PROVIDERS = (
	lrclib  => 'Plugins::LyrionDashboard::Lyrics::LRCLIB',
	netease => 'Plugins::LyrionDashboard::Lyrics::NetEase',
);

# What is cached was chosen under the previous settings.
$prefs->setChange(sub { Plugins::LyrionDashboard::Lyrics::Cache->clear }, qw(lyricsProviders durationTolerance));

my %running;

=head2 fetch( $class, \%args, $cb )

Resolve lyrics from the web, args being track_id, artist, title, album, duration and force.

$cb is called once, possibly before fetch returns, with { lyrics, synced, source } and "versions" when a
provider offered several uploads, winner first. source is the winning provider, "none", or "unavailable"
when no provider could be reached. An incomplete search is cached only if it found synced lyrics.
Identical concurrent calls share one search.

=cut

sub fetch {
	my ($class, $args, $cb) = @_;

	my ($trackId, $artist, $title, $album) = map { defined $_ ? $_ : '' } @{$args}{qw(track_id artist title album)};

	if ($title eq '' || $artist eq '') {
		main::INFOLOG && $log->is_info && $log->info("lyrics: search skipped, track $trackId has no artist or title");
		return $cb->(_nothing('none'));
	}
	my $duration = defined $args->{duration} ? $args->{duration} : '';
	if (grep { length > MAX_FIELD_LEN } $trackId, $artist, $title, $album, $duration) {
		main::INFOLOG && $log->is_info && $log->info('lyrics: search skipped, a metadata field exceeds ' . MAX_FIELD_LEN . ' chars');
		return $cb->(_nothing('none'));
	}

	# Streams like a Deezer flow keep one track_id across songs.
	my $cacheKey = "$trackId|$artist|$title";
	if (!$args->{force} && (my $cached = Plugins::LyrionDashboard::Lyrics::Cache->get($cacheKey))) {
		main::INFOLOG && $log->is_info && $log->info("lyrics: cache hit for '$title' by '$artist' (source=$cached->{source}), no search made");
		return $cb->({%$cached});
	}

	my $searchKey = join "\0", $trackId, $artist, $title, $album, $duration;
	if (my $search = $running{$searchKey}) {
		push @{ $search->{waiting} }, $cb;
		return;
	}

	my @providers = _enabledProviders();
	my $search = $running{$searchKey} = {
		key       => $searchKey,
		cacheKey  => $cacheKey,
		query     => { artist => $artist, title => $title, album => $album, duration => $duration },
		providers => \@providers,
		asked     => scalar @providers,
		lost      => 0,
		started   => time,
		waiting   => [$cb],
	};
	main::INFOLOG && !@providers && $log->is_info && $log->info('lyrics: web search disabled, no provider in the settings');
	_askNext($search);
	return;
}

sub _nothing {
	my ($source) = @_;
	return { lyrics => undef, synced => undef, source => $source };
}

sub _enabledProviders {
	my $names = $prefs->get('lyricsProviders');
	return grep { $PROVIDERS{$_} } map { lc strip($_) } split /,/, defined $names ? $names : '';
}

sub _askNext {
	my ($search) = @_;

	my $name = shift @{ $search->{providers} };
	if (!defined $name) {
		return _finish($search, $search->{plain}) if $search->{plain};
		return _finish($search, _nothing($search->{lost} && $search->{lost} == $search->{asked} ? 'unavailable' : 'none'));
	}

	my $started = time;
	my $settled;
	my $done = sub {
		return if $settled++;
		return _heard($search, $name, int((time - $started) * 1000), $_[0]);
	};
	eval { $PROVIDERS{$name}->find($search->{query}, $done); 1 } or $done->({ failed => "$@" });
	return;
}

sub _heard {
	my ($search, $name, $ms, $outcome) = @_;

	if (defined $outcome->{unreachable}) {
		$search->{lost}++;
		$log->warn("lyrics: $name unreachable after $ms ms ($outcome->{unreachable})");
		return _askNext($search);
	}
	if (defined $outcome->{failed}) {
		$log->warn("lyrics: $name failed after $ms ms ($outcome->{failed})");
		return _askNext($search);
	}

	my $found = $outcome->{found};
	if (!$found || !(truthy($found->{lyrics}) || truthy($found->{synced}))) {
		main::INFOLOG && $log->is_info && $log->info("lyrics: $name has no match ($ms ms)");
		return _askNext($search);
	}

	my $result = { lyrics => $found->{lyrics}, synced => $found->{synced}, source => $name };
	$result->{versions} = $found->{versions} if $found->{versions};
	return _finish($search, $result) if truthy($result->{synced});

	if (!$search->{plain}) {
		main::INFOLOG && $log->is_info && $log->info("lyrics: $name has plain lyrics only, asking the next providers for synced ones");
		$search->{plain} = $result;
	}
	return _askNext($search);
}

sub _finish {
	my ($search, $result) = @_;

	my ($synced, $plain) = map { truthy($result->{$_}) } qw(synced lyrics);
	if (main::INFOLOG && $log->is_info) {
		$log->info(sprintf "lyrics: '%s' by '%s' -> %s (synced=%d, plain=%d) in %d ms",
			@{ $search->{query} }{qw(title artist)}, $result->{source}, $synced, $plain, (time - $search->{started}) * 1000);
	}
	if ($synced || !$search->{lost}) {
		Plugins::LyrionDashboard::Lyrics::Cache->set($search->{cacheKey}, $result, $synced || $plain ? TTL_HIT : TTL_MISS);
	}
	else {
		main::INFOLOG && $log->is_info && $log->info('lyrics: a provider was unreachable, result not cached');
	}

	delete $running{ $search->{key} };
	for my $cb (@{ $search->{waiting} }) {
		eval { $cb->({%$result}); 1 } or $log->error("lyrics: answering failed: $@");
	}
	return;
}

1;

#!/usr/bin/perl
# Runs the plugin's lyrics modules inside Lyrion's own event loop and HTTP client, without a server.
# usage: lyrics_harness.pl LYRION_SOURCE PLUGIN_DIR MODE < job.json > answer.json
#   fetch   {prefs, jobs: [args]}   every fetch started at once, one result per job
#   match   [[asked, got, title, duration], ...]
#   self    runs the assertions on cache, single flight and callbacks; needs the mock providers

use strict;
use warnings;

use File::Spec::Functions qw(rel2abs);
use FindBin ();

our ($cachedir, $logdir, $prefsdir, $LIB, $PLUGIN, $MODE);

BEGIN {
	($LIB, $PLUGIN, $MODE) = splice @ARGV, 0, 3;
	$_ = rel2abs($_) for $LIB, $PLUGIN;
	$FindBin::Bin = $LIB;
	my %constants = (
		SCANNER => 0, RESIZER => 0, ISACTIVEPERL => 0, ISWINDOWS => 0, ISMAC => 0, TRANSCODING => 0, PERFMON => 0, DEBUGLOG => 1, INFOLOG => 1,
		STATISTICS => 0, SB1SLIMP3SYNC => 0, WEBUI => 1, NOMYSB => 1, LOCALFILE => 0, NOBROWSECACHE => 1, SLIM_SERVICE => 0,
	);
	no strict 'refs';
	for my $name (keys %constants) {
		my $value = $constants{$name};
		*{"main::$name"} = sub () { $value };
	}
	$ENV{LIBEV_FLAGS} = 1;
	$ENV{PERL_ANYEVENT_MODEL} = 'EV';
	chdir $LIB or die "$LIB: $!";
	unshift @INC, $LIB, sub {
		my (undef, $file) = @_;
		$file =~ s{^Plugins/LyrionDashboard/}{} or return;
		open my $fh, '<', "$PLUGIN/$file" or return;
		return $fh;
	};
}

use Slim::bootstrap;
use Slim::Utils::OSDetect;
BEGIN { Slim::bootstrap->loadModules }

use EV;
use AnyEvent;
use File::Temp qw(tempdir);
use JSON::XS;
use Time::HiRes qw(time);

BEGIN {
	$logdir = $cachedir = $prefsdir = tempdir(CLEANUP => 1);
	# Slim::Utils::Prefs takes its directory from the command line alone.
	@ARGV = ('--prefsdir', $prefsdir);
	Slim::Utils::OSDetect::init();
}

use Slim::Utils::Log;
use Slim::Utils::Prefs;
use Slim::Utils::SQLiteHelper;

BEGIN {
	Slim::Utils::Log->init({ logdir => $logdir, logconf => "$logdir/log.conf" });
	*Slim::Control::Request::notifyFromArray = sub { };
	Slim::Utils::Prefs::init();
	Slim::Utils::Log->addLogCategory({ category => 'plugin.lyriondashboard', defaultLevel => 'DEBUG', description => 'x' });
}

use Slim::Networking::Async::HTTP;
use Slim::Networking::SimpleAsyncHTTP;
use Slim::Utils::Network;
use Slim::Utils::Timers;

preferences('server')->set($_->[0], $_->[1]) for [cachedir => $cachedir], [maxRedirects => 7], [remotestreamtimeout => 15];
Slim::Networking::Async::HTTP->init;
sub idle { return EV::loop(EV::LOOP_NONBLOCK) }

use Plugins::LyrionDashboard::Lyrics;
use Plugins::LyrionDashboard::Lyrics::Match;

my $json   = JSON::XS->new->utf8->canonical->allow_nonref;
my $prefs  = preferences('plugin.lyriondashboard');
my $Lyrics = 'Plugins::LyrionDashboard::Lyrics';
my $Cache  = 'Plugins::LyrionDashboard::Lyrics::Cache';
my $Match  = 'Plugins::LyrionDashboard::Lyrics::Match';

sub runUntil {
	my ($ready, $limit) = @_;
	my $end   = time + $limit;
	my $ticks = EV::timer(0.02, 0.02, sub { });
	EV::loop(EV::LOOP_ONESHOT) while !$ready->() && time < $end;
	return $ready->();
}

sub setPrefs {
	my ($values) = @_;
	$prefs->set($_, $values->{$_}) for keys %$values;
	return;
}

binmode $_, ':raw' for *STDIN, *STDOUT;
setPrefs({ durationTolerance => 3 });
my %MODES = (fetch => \&fetchAll, match => \&matchAll, self => \&selfTest);
$MODES{$MODE}->();

sub fetchAll {
	# Counting what got cached needs every result kept.
	local $Plugins::LyrionDashboard::Lyrics::Cache::MAX_ENTRIES = 1000;
	my $work = $json->decode(do { local $/ = undef; <STDIN> });
	setPrefs($work->{prefs});

	my ($open, @results, @calls) = (scalar @{ $work->{jobs} });
	my ($slowest, $last) = (0, time);
	my $pulse = EV::timer(0.01, 0.01, sub {
		$slowest = time - $last if time - $last > $slowest;
		$last = time;
	});
	for my $i (0 .. $#{ $work->{jobs} }) {
		$Lyrics->fetch($work->{jobs}[$i], sub {
			$results[$i] = $_[0];
			$open-- if !$calls[$i]++;
		});
	}
	runUntil(sub { !$open }, $work->{limit} || 50);
	runUntil(sub { 0 }, 0.3);
	print $json->encode({ results => \@results, calls => \@calls, slowest => $slowest, cached => $Cache->size });
	return;
}

sub matchAll {
	my @answers;
	for my $case (@{ $json->decode(do { local $/ = undef; <STDIN> }) }) {
		my ($asked, $got, $duration) = @$case;
		no strict 'refs';
		push @answers, {
			normalize   => [map { &{"${Match}::normalize"}($_) } $asked, $got],
			fold        => [map { &{"${Match}::foldName"}($_) } $asked, $got],
			article     => [map { &{"${Match}::dropArticle"}($_) } $asked, $got],
			artists     => &{"${Match}::artistsMatch"}($asked, $got) ? 1 : 0,
			request     => &{"${Match}::matchesRequest"}({ artist => $got, title => $asked, duration => 200 }, $asked, $got, $duration) ? 1 : 0,
			lines       => [&{"${Match}::splitLines"}(&{"${Match}::strip"}($asked))],
			credit      => &{"${Match}::strip"}($got) =~ $Plugins::LyrionDashboard::Lyrics::NetEase::CREDIT ? 1 : 0,
			seconds     => defined &{"${Match}::seconds"}($duration) ? lc sprintf('%.6f', &{"${Match}::seconds"}($duration)) : undef,
		};
	}
	print $json->encode(\@answers);
	return;
}

sub selfTest {
	require Test::More;
	Test::More->import('no_plan');

	setPrefs({ lyricsProviders => 'lrclib,netease', lrclibTimeout => 2 });
	my $mock = $ENV{LD_LRCLIB_SITE};
	my $asked = sub {
		my ($title) = @_;
		my $count;
		Slim::Networking::SimpleAsyncHTTP->new(sub { $count = $json->decode($_[0]->content) }, sub { $count = $_[1] }, { timeout => 3 })
			->get("$mock/count?title=$title");
		runUntil(sub { defined $count }, 5);
		return $count;
	};
	my $fetch = sub {
		my ($title, %more) = @_;
		my @answers;
		$Lyrics->fetch({ track_id => '1', artist => 'Muse', title => $title, duration => '200', %more }, sub { push @answers, $_[0] });
		runUntil(sub { scalar @answers }, 15);
		return $answers[0];
	};

	my $clock = 1_000_000;
	{
		no warnings 'redefine';
		*Plugins::LyrionDashboard::Lyrics::Cache::now = sub { $clock };
	}

	my @shared;
	for my $n (1 .. 3) {
		$Lyrics->fetch({ track_id => '1', artist => 'Muse', title => 'selfslow', duration => '200' }, sub {
			push @shared, $_[0];
			$_[0]{mine} = $n;
			die "a broken caller\n" if $n == 1;
		});
	}
	runUntil(sub { @shared == 3 }, 10);
	is(scalar @shared, 3, 'three identical concurrent calls are all answered, past a dying callback');
	is($asked->('selfslow'), 1, '... by one search');
	is(join(',', map { $_->{mine} } @shared), '1,2,3', '... with a result each');
	is($fetch->('selfslow')->{mine}, undef, 'a caller cannot alter the cached result');
	is($asked->('selfslow'), 1, 'a hit is cached');
	$fetch->('selfslow', force => 1);
	is($asked->('selfslow'), 2, 'force searches again');
	$clock += 24 * 3600 - 1;
	$fetch->('selfslow');
	is($asked->('selfslow'), 2, 'a hit lasts 24 hours');
	$clock += 1;
	$fetch->('selfslow');
	is($asked->('selfslow'), 3, '... and no more');

	$fetch->('selfslow');
	setPrefs({ durationTolerance => 4 });
	$fetch->('selfslow');
	is($asked->('selfslow'), 4, 'another tolerance searches again');
	setPrefs({ durationTolerance => 3 });

	is($fetch->('selfmiss')->{source}, 'none', 'nothing found');
	my $miss = $asked->('selfmiss');
	$clock += 3599;
	$fetch->('selfmiss');
	is($asked->('selfmiss'), $miss, 'a miss lasts an hour');
	$clock += 1;
	$fetch->('selfmiss');
	is($asked->('selfmiss'), 2 * $miss, '... and no more');

	is($fetch->('selfdown')->{source}, 'unavailable', 'no provider answers');
	$fetch->('selfdown');
	is($asked->('selfdown'), 2, 'an outage is not cached');
	is($fetch->('selfhalf')->{source}, 'lrclib', 'plain lyrics while the other provider is down');
	$fetch->('selfhalf');
	is($asked->('selfhalf') > 3, 1, '... are not cached');
	$fetch->('selfkept');
	$fetch->('selfkept');
	is($asked->('selfkept'), 1, 'synced lyrics are cached even so');

	is($fetch->('')->{source}, 'none', 'no title');
	is($fetch->('x' x 513)->{source}, 'none', 'a field over 512 characters');
	is($fetch->("\x{e9}" x 512)->{source}, 'none', '512 accented characters are searched');

	setPrefs({ lyricsProviders => '' });
	is($fetch->('selfslow', force => 1)->{source}, 'none', 'no provider enabled');
	setPrefs({ lyricsProviders => ' NetEase , nosuch' });
	is($fetch->('selfslow', force => 1)->{source}, 'none', 'provider names are trimmed, any case, unknown ones ignored');
	setPrefs({ lyricsProviders => 'lrclib,netease' });

	{
		no warnings 'redefine';
		local *Slim::Networking::SimpleAsyncHTTP::hasSSL = sub { 0 };
		local *Plugins::LyrionDashboard::Lyrics::NetEase::BASE = sub { 'https://127.0.0.1:1' };
		my $answer;
		Plugins::LyrionDashboard::Lyrics::HTTP->getJSON(
			{ url => 'https://127.0.0.1:1/x', query => [], headers => {}, timeout => 2 }, sub { $answer = $_[0] }, sub { });
		like($answer->{error}, qr/IO::Socket::SSL/, 'https without IO::Socket::SSL is a failure, not plain http');
	}
	{
		no warnings 'redefine';
		local *Plugins::LyrionDashboard::Lyrics::LRCLIB::find = sub { die "broken provider\n" };
		is($fetch->('selfbroken')->{source}, 'netease', 'a dying provider does not break the chain');
	}
	{
		no warnings 'redefine';
		local *Plugins::LyrionDashboard::Lyrics::LRCLIB::_conclude = sub { die "broken later\n" };
		is($fetch->('selfbroken', force => 1)->{source}, 'netease', '... nor one dying in an answer');
	}
	is($fetch->('selfstall')->{source}, 'unavailable', 'an answer stopping in its headers is given up on');

	$Cache->clear;
	$Cache->set("key$_", { source => $_ }, 60) for 1 .. 200;
	$Cache->get('key1');
	$Cache->set('key1001', {}, 60);
	is($Cache->size, 200, 'the cache is bounded');
	is(defined $Cache->get('key1') && !defined $Cache->get('key2'), 1, '... dropping the least recently used');
	$clock += 60;
	$Cache->set('fresh', {}, 60);
	is($Cache->size, 1, 'expired entries go on the next write');

	return;
}

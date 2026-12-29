#!/usr/bin/perl
# Runs Library.pm on database files, with Lyrion replaced by stubs and its timers by a queue.
# usage: library_harness.pl LYRION_SOURCE PLUGIN_SRC MODE DIR < job.json
#   answer   {source, lyrics: [ids], tracks: [ids], limits: [n]}   prints every answer as JSON
#   percent  prints the shares of every part of the totals 1 to 400
#   time     prints slices, busy, longest and cold recentCovers milliseconds as JSON
#   self     assertions on the cache, the single flight and the scans, in TAP

use strict;
use warnings;

use Test::More ();

my ($lyrion, $plugin, $mode, $dir);
our ($clock, @timers, %listeners, $dbh, $scanning, $library, %pref, @errors);

BEGIN {
	($lyrion, $plugin, $mode, $dir) = @ARGV;
	my ($major) = $] =~ /^5\.0(\d\d)/;
	unshift @INC, glob("$lyrion/CPAN/arch/5.$major/*-linux*"), "$lyrion/CPAN/arch/5.$major", "$lyrion/lib", "$lyrion/CPAN";
	push @INC, sub {
		my (undef, $file) = @_;
		$file =~ s{^Plugins/LyrionDashboard/}{} or return;
		open my $fh, '<', "$plugin/$file" or return;
		return $fh;
	};

	$clock = 0;
	*CORE::GLOBAL::time = sub () { CORE::time() + $clock };
	*main::INFOLOG = sub () { 0 };

	my $stub = sub {
		my ($package, %subs) = @_;
		(my $file = "$package.pm") =~ s{::}{/}g;
		$INC{$file} = __FILE__;
		no strict 'refs';
		*{"${package}::$_"} = $subs{$_} for keys %subs;
	};
	my $export = sub { my ($name, $code) = @_; return sub { no strict 'refs'; *{ caller() . "::$name" } = $code } };

	$stub->('Slim::Schema', hasLibrary => sub { $library }, dbh => sub { $dbh });
	$stub->('Slim::Music::Import', stillScanning => sub { ref $scanning ? $scanning->() : $scanning });
	$stub->('Slim::Control::Request',
		subscribe   => sub { $listeners{ $_[0] } = $_[0] },
		unsubscribe => sub { delete $listeners{ $_[0] } },
	);
	$stub->('Slim::Utils::Timers',
		setTimer   => sub { my ($object, $when, $code, @args) = @_; push @timers, [$code, $object, @args] },
		killTimers => sub { my ($object, $code) = @_; @timers = grep { $_->[0] != $code } @timers },
	);
	$stub->('Slim::Utils::OSDetect', dirsFor => sub { $dir });
	$stub->('Slim::Utils::Log', import => $export->(logger => sub { bless {}, 'StubLog' }));
	$stub->('Slim::Utils::Prefs',
		import => $export->(preferences => sub { bless {}, 'StubPrefs' }),
		dir    => sub { $dir },
	);
	no warnings 'once';
	*StubLog::error   = sub { push @errors, $_[1] };
	*StubLog::is_info = sub { 0 };
	*StubPrefs::get   = sub { $pref{ $_[1] } };
}

use DBI;
use DBD::SQLite;
use JSON::XS;
use Time::HiRes ();

use Plugins::LyrionDashboard::Library;

my $class = 'Plugins::LyrionDashboard::Library';
my $stats = 'Plugins::LyrionDashboard::Library::Stats';
($scanning, $library, $pref{playCountsSource}) = (0, 1, 'auto');

sub connection {
	my $handle = DBI->connect("dbi:SQLite:dbname=$dir/library.db", '', '', { RaiseError => 1, PrintError => 0 });
	$handle->do("ATTACH '$dir/persist.db' AS persistentdb");
	$handle->do("PRAGMA $_") for 'cache_size = 2000', 'persistentdb.cache_size = 2000';
	return $handle;
}

sub slice_code { return \&Plugins::LyrionDashboard::Library::_slice }

# Fires the timers of the running computation, at most $limit of them.
sub run_slices {
	my ($limit) = @_;
	my $count = 0;
	while (!defined $limit || $count < $limit) {
		my ($index) = grep { $timers[$_][0] == slice_code() } 0 .. $#timers;
		last if !defined $index;
		my ($code, @args) = @{ splice @timers, $index, 1 };
		$code->(@args);
		$count++;
	}
	return $count;
}

sub fetch {
	my ($result, $calls) = (undef, 0);
	$class->stats(sub { $result = shift; $calls++ });
	run_slices();
	die "stats answered $calls times: @errors" if $calls != 1;
	return $result;
}

if ($mode eq 'percent') {
	print encode_json([map { my $total = $_; [map { $stats->can('_percent')->($_, $total) } 0 .. $total] } 0 .. 400]);
	exit;
}

$dbh = connection();

if ($mode eq 'answer') {
	my $job = decode_json(do { local $/ = undef; <STDIN> });
	$pref{playCountsSource} = $job->{source};
	my %cold = map { $_ => $class->recentCovers($_) } @{ $job->{limits} };
	print encode_json({
		cold   => \%cold,
		stats  => fetch(),
		recent => { map { $_ => $class->recentCovers($_) } @{ $job->{limits} } },
		random => { map { $_ => $class->randomCovers($_) } @{ $job->{limits} } },
		lyrics => [map { scalar $class->trackLyrics($_) } @{ $job->{lyrics} }],
		tracks => [map { scalar $class->trackStats($_) } @{ $job->{tracks} }],
		errors => \@errors,
	});
	exit;
}

if ($mode eq 'time') {
	my $started = Time::HiRes::time();
	$class->recentCovers(200);
	my $cold = Time::HiRes::time() - $started;
	my ($source, $apc) = Plugins::LyrionDashboard::Library::_source($dbh);
	my $run = $stats->new(dbh => $dbh, source => $source, apc => $apc, history => "$dir/apc_external.db");
	my ($slices, $busy, $longest, $more) = (0, 0, 0, 1);
	while ($more) {
		my $began = Time::HiRes::time();
		$more = $run->step;
		my $elapsed = Time::HiRes::time() - $began;
		$slices++;
		$busy += $elapsed;
		$longest = $elapsed if $elapsed > $longest;
	}
	print encode_json({
		slices => $slices, busy => $busy * 1000, longest => $longest * 1000, cold_recent => $cold * 1000,
	});
	exit;
}

BEGIN { Test::More->import }

my @watch = \&Plugins::LyrionDashboard::Library::_watch;
my $running = sub { scalar grep { $_->[0] == slice_code() } @timers };

$class->init;
is(scalar keys %listeners, 1, 'subscribed to the end of the scans');

{
	my @answers;
	$class->stats(sub { push @answers, $_[0] }) for 1 .. 3;
	$class->stats(sub { die "client gone\n" });
	is($running->(), 1, 'concurrent callers share one computation');
	is(scalar @answers, 0, 'the first callers wait');
	run_slices();
	is(scalar @answers, 3, 'every caller answered once, although another died');
	ok($answers[0]{songs_total}, 'with figures');
	isnt($answers[0], $answers[1], 'and a copy each');
	is(scalar @errors, 1, 'the failing callback is logged');
	@errors = ();
}

my $songs = fetch()->{songs_total};
is($running->(), 0, 'nothing recomputed when nothing changed');
$clock += 120;
fetch();
is($running->(), 0, 'nor later');

sub add_track {
	my ($id) = @_;
	$dbh->do('INSERT INTO tracks (id, url, urlmd5, audio) VALUES (?, ?, ?, 1)', undef, $id, "file:///new/$id", "new$id");
	return;
}

add_track(900001);
is(fetch()->{songs_total}, $songs, 'the known figures are served while recomputing');
is(fetch()->{songs_total}, $songs + 1, 'then the new ones');

add_track(900002);
fetch();
is(fetch()->{songs_total}, $songs + 1, 'at most one computation a minute');
$clock += 61;
$watch[0]->();
run_slices();
is(fetch()->{songs_total}, $songs + 2, 'the watch refreshes without a request');

add_track(900003);
$clock += 200;
$watch[0]->();
is($running->(), 0, 'less often when nobody looks');
$clock += 401;
$watch[0]->();
is($running->(), 1, 'but still');
run_slices();
is(scalar(grep { $_->[0] == $watch[0] } @timers), 1, 'one watch timer');

$clock += 86400;
$class->stats(sub { });
is($running->(), 1, 'recomputed on a new day');

{
	run_slices(3);
	$scanning = 1;
	my $answer;
	$class->stats(sub { $answer = shift });
	is($answer->{songs_total}, $songs + 3, 'the known figures are served during a scan');
	run_slices();
	is($running->(), 0, 'a scan stops the computation');
	add_track(900004);
	$clock += 3600;
	is(fetch()->{songs_total}, $songs + 3, 'nothing computed during a scan');
	$scanning = 0;
	$_->() for values %listeners;
	fetch();
	is(fetch()->{songs_total}, $songs + 4, 'recomputed as soon as the scan ends');
}

{
	add_track(900005);
	$clock += 61;
	$class->stats(sub { });
	run_slices(3);
	add_track(900006);
	$dbh = connection();
	run_slices();
	is(fetch()->{songs_total}, $songs + 6, 'started again on a new database handle');
	is(scalar @errors, 0, 'silently');
}

{
	$dbh->do('ALTER TABLE genres RENAME TO genres_gone');
	add_track(900007);
	$clock += 61;
	fetch();
	is(fetch()->{songs_total}, $songs + 6, 'the known figures survive an error');
	like($errors[0], qr/genres/, 'which is logged');
}

# From here on without any known result.
sub forget {
	$class->shutdown;
	@timers = ();
	@errors = ();
	delete $INC{'Plugins/LyrionDashboard/Library.pm'};
	local $SIG{__WARN__} = sub { warn @_ if $_[0] !~ / redefined at / };
	require Plugins::LyrionDashboard::Library;
	return;
}

{
	forget();
	is(fetch(), undef, 'undef on an error without known figures');
	$dbh->do('ALTER TABLE genres_gone RENAME TO genres');
	ok(fetch(), 'and another try at the next request');

	forget();
	$library = 0;
	is(fetch(), undef, 'undef without a library');
	is_deeply($class->recentCovers(5), [], 'no recent covers');
	is_deeply($class->randomCovers(5), [], 'no random covers');
	is($class->trackLyrics(1), undef, 'no lyrics');
	is($class->trackStats(1), undef, 'no figures');
	$library = 1;

	forget();
	my @answers;
	$class->stats(sub { push @answers, $_[0] });
	run_slices(3);
	$scanning = 1;
	run_slices();
	is(scalar @answers, 1, 'a first request is answered although a scan started');
	is(fetch()->{songs_total}, $songs + 7, 'and those figures are kept');
	add_track(900008);
	$clock += 300;
	fetch();
	is(fetch()->{songs_total}, $songs + 7, 'refreshed seldom during the scan');
	$clock += 301;
	fetch();
	is(fetch()->{songs_total}, $songs + 8, 'but refreshed');
	$scanning = 0;

	forget();
	@answers = ();
	$class->stats(sub { push @answers, $_[0] });
	run_slices(3);
	$_->() for values %listeners;
	Plugins::LyrionDashboard::Library::_rescanned();
	is($running->(), 2, 'the end of a scan restarts the computation');
	run_slices();
	is(scalar @answers, 1, 'its waiting callers are answered once');

	forget();
	@answers = ();
	$class->stats(sub { push @answers, $_[0] });
	my $calls = 0;
	$scanning = sub { Plugins::LyrionDashboard::Library::_rescanned() if $calls++ == 1; 0 };
	run_slices();
	is(scalar @answers, 1, 'also when the check for a scan is what announces its end');
	$scanning = 0;

	forget();
	@answers = ();
	$class->stats(sub { push @answers, $_[0] });
	run_slices(1);
	$class->shutdown;
	is_deeply(\@answers, [undef], 'a shutdown answers the waiting callers');
	is($running->(), 0, 'and stops');
}

done_testing();

package Plugins::LyrionDashboard::Lyrics::LRCLIB;

use strict;
use warnings;

use URI::Escape qw(uri_escape_utf8);

use Slim::Utils::Log;
use Slim::Utils::Prefs;

use Plugins::LyrionDashboard::Lyrics::HTTP;
use Plugins::LyrionDashboard::Lyrics::Match qw(byLength dropArticle durationClose lengthLabel seconds truthy);

use constant {
	SITE            => $ENV{LD_LRCLIB_SITE} || 'https://lrclib.net',
	USER_AGENT      => 'lyrion-custom-data (https://github.com/werdeil)',
	DEFAULT_TIMEOUT => 15,
	# Each version carries a full lyrics body into the cache.
	MAX_VERSIONS    => 5,
};

my $log   = logger('plugin.lyriondashboard');
my $prefs = preferences('plugin.lyriondashboard');

=head2 find( $class, \%query, $done )

Ask LRCLIB for a track: the exact "get", then "search" unless that gave a synced record of this very recording.

A synced record of another length only serves its plain text. $done gets { found }, with "versions", or
{ unreachable } on a connection failure, a 429 or a 5xx, or { failed }.

=cut

sub find {
	my ($class, $query, $done) = @_;

	my $seconds = seconds($query->{duration});
	my $track = {
		%$query,
		seconds  => $seconds,
		others   => [],
		attempts => [_attempts(@{$query}{qw(artist title album)})],
		done     => $done,
	};

	my @params = (artist_name => $query->{artist}, track_name => $query->{title});
	push @params, album_name => $query->{album} if length $query->{album};
	# LRCLIB's signature is indexed on whole seconds.
	push @params, duration => _wholeSeconds($seconds) if defined $seconds;

	return _request($track, 'get', \@params, sub {
		my ($answer) = @_;
		my $status = $answer->{status} || 0;
		return $done->({ unreachable => "lrclib answered HTTP $status" }) if _overloaded($status);

		$track->{record} = $answer->{data};
		main::DEBUGLOG && !defined $answer->{data} && $log->is_debug
			&& $log->debug('lrclib: get gave no record (' . ($answer->{error} || $answer->{invalid} || "HTTP $status") . '), falling back to search');
		return _conclude($track) if defined $answer->{data} && truthy(_version($answer->{data}, $seconds)->{synced});
		return _search($track);
	});
}

sub _wholeSeconds {
	my ($seconds) = @_;
	die "not a finite duration\n" if $seconds != $seconds || abs($seconds) == 9**9**9;
	return sprintf '%.0f', int($seconds) + 0;
}

sub _overloaded {
	my ($status) = @_;
	return $status == 429 || $status >= 500;
}

sub _request {
	my ($track, $endpoint, $params, $onAnswer) = @_;

	my $done    = $track->{done};
	my $timeout = $prefs->get('lrclibTimeout') || '';
	return Plugins::LyrionDashboard::Lyrics::HTTP->getJSON({
		url     => SITE . "/api/$endpoint",
		query   => $params,
		headers => { 'User-Agent' => USER_AGENT },
		timeout => $timeout =~ /^[0-9]+\z/ && $timeout > 0 ? $timeout : DEFAULT_TIMEOUT,
	}, $onAnswer, sub { $done->({ failed => $_[0] }) });
}

# Most specific first; the search exists to forgive the album and article mismatches "get" won't.
sub _attempts {
	my ($artist, $title, $album) = @_;

	my @names = ([$artist, $title]);
	my @loose = (dropArticle($artist), dropArticle($title));
	push @names, \@loose if $loose[0] ne $artist || $loose[1] ne $title;

	my @attempts;
	for my $name (@names) {
		my @base = (artist_name => $name->[0], track_name => $name->[1]);
		push @attempts, [@base, album_name => $album] if length $album;
		push @attempts, \@base;
	}
	return @attempts;
}

sub _version {
	my ($record, $seconds) = @_;

	die "lrclib: unexpected record\n" if ref $record ne 'HASH';
	return {
		lyrics   => $record->{plainLyrics},
		synced   => durationClose($record, $seconds) ? $record->{syncedLyrics} : undef,
		album    => $record->{albumName},
		duration => $record->{duration},
	};
}

sub _search {
	my ($track) = @_;

	my $params = shift @{ $track->{attempts} } or return _conclude($track);

	return _request($track, 'search', $params, sub {
		my ($answer) = @_;

		return $track->{done}->({ unreachable => $answer->{error} }) if defined $answer->{error};

		my $status = $answer->{status};
		if ($status != 200) {
			main::INFOLOG && $log->is_info && $log->info("lrclib: search returned HTTP $status");
			return _search($track) if !_overloaded($status);
			return _conclude($track) if defined $track->{record};
			return $track->{done}->({ unreachable => "lrclib answered HTTP $status" });
		}
		die "lrclib: unreadable search answer: $answer->{invalid}\n" if defined $answer->{invalid};

		return _weigh($track, $answer->{data}, $params) ? _conclude($track) : _search($track);
	});
}

# True once the track's record is a synced one, which ends the search.
sub _weigh {
	my ($track, $results, $params) = @_;

	$results = [] if !truthy($results);
	die "lrclib: unexpected search answer\n" if ref $results ne 'ARRAY' || grep { ref ne 'HASH' } @$results;

	my $seconds = $track->{seconds};
	my @close   = grep { durationClose($_, $seconds) } @$results;
	my @synced  = grep { truthy($_->{syncedLyrics}) } @close;
	if (main::INFOLOG && $log->is_info) {
		my %asked = @$params;
		$log->info(sprintf "lrclib: search (artist='%s', album=%s) returned %d candidate(s), %d of this length, %d of those synced",
			$asked{artist_name}, defined $asked{album_name} ? "'$asked{album_name}'" : 'none',
			scalar @$results, scalar @close, scalar @synced);
	}

	my $record = $track->{record};
	if (@synced) {
		my @plain  = grep { !truthy($_->{syncedLyrics}) } @close;
		my @ranked = (byLength(\@synced, $seconds), byLength(\@plain, $seconds));
		push @ranked, $record if defined $record && !grep { _sameId($_, $record) } @ranked;
		($track->{record}, @{ $track->{others} }) = @ranked;
		return 1;
	}

	my @pool = @close ? @close : @$results;
	if (@pool && !@{ $track->{others} }) {
		if (defined $record) {
			$track->{others} = [grep { !_sameId($_, $record) } @pool];
		}
		else {
			($track->{record}, @{ $track->{others} }) = @pool;
		}
	}
	return 0;
}

sub _sameId {
	my ($id, $other) = map { $_->{id} } @_;
	return defined $id && defined $other ? "$id" eq "$other" : !defined $id && !defined $other;
}

sub _conclude {
	my ($track) = @_;

	my ($record, $seconds) = @{$track}{qw(record seconds)};
	if (!truthy($record)) {
		main::INFOLOG && $log->is_info && $log->info('lrclib: no record, catalogue search: '
			. SITE . '/search/' . uri_escape_utf8("$track->{artist} $track->{title}", '^A-Za-z0-9_.~-'));
		return $track->{done}->({});
	}

	my @records = ($record, @{ $track->{others} });
	$#records = MAX_VERSIONS - 1 if @records > MAX_VERSIONS;
	my @versions = map { _version($_, $seconds) } @records;
	my $synced   = $versions[0]{synced};

	my ($id, $length) = @{$record}{qw(id duration)};
	$id = 'without id' if !defined $id;
	main::INFOLOG && truthy($record->{syncedLyrics}) && !truthy($synced) && $log->is_info && $log->info(sprintf
		'lrclib: %s/tracks/%s is %ss, this track is %ds - its timings dropped', SITE, $id, $length, $seconds);
	main::DEBUGLOG && $log->is_debug
		&& $log->debug(sprintf 'lrclib: record %s (%s), synced=%d', $id, lengthLabel($length), truthy($synced));

	return $track->{done}->({
		found => { lyrics => $record->{plainLyrics}, synced => $synced, versions => \@versions },
	});
}

1;

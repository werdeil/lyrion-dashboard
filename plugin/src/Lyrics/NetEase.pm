package Plugins::LyrionDashboard::Lyrics::NetEase;

use strict;
use warnings;
use utf8;

use Slim::Utils::Log;

use Plugins::LyrionDashboard::Lyrics::HTTP;
use Plugins::LyrionDashboard::Lyrics::Match qw(
	byLength isNumber lengthLabel matchesRequest seconds splitLines strip truthy
);

use constant {
	BASE    => $ENV{LD_NETEASE_BASE} || 'https://music.163.com/api',
	TIMEOUT => 6,
};

# NetEase refuses the default agents.
my %HEADERS = (
	'User-Agent' => 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36',
	'Referer'    => 'https://music.163.com/',
);

# NetEase prepends the song credits as timed lines, in Chinese whatever the song's language.
our $CREDIT = qr/^\[[\d:.]+\]\s*(?:作词|作詞|作曲|编曲|編曲|制作人|製作人|监制|混音|母带|录音|和声|出品|词|曲)\s*[:：]/;

my $log = logger('plugin.lyriondashboard');

=head2 find( $class, \%query, $done )

Search NetEase Cloud Music, keep the hit that is the requested track and fetch its LRC, returned as plain
text when it has no timestamps. $done gets { found }, {}, { unreachable } or { failed }.

=cut

sub find {
	my ($class, $query, $done) = @_;

	my ($artist, $title) = @{$query}{qw(artist title)};
	return _request($done, 'cloudsearch/pc', [s => "$artist $title", type => 1, limit => 10, offset => 0], sub {
		my ($answer) = @_;

		my $songs = _songs($answer);
		my $song  = _pick($songs, $query);
		if (!$song) {
			main::INFOLOG && @$songs && $log->is_info
				&& $log->info(sprintf "netease: %d search results, none is '%s' by '%s'", scalar @$songs, $title, $artist);
			return $done->({});
		}
		return _lyric($song, $done);
	});
}

sub _request {
	my ($done, $endpoint, $params, $onAnswer) = @_;

	return Plugins::LyrionDashboard::Lyrics::HTTP->getJSON({
		url     => BASE . "/$endpoint",
		query   => $params,
		headers => \%HEADERS,
		timeout => TIMEOUT,
	}, sub {
		my ($answer) = @_;
		my $lost = defined $answer->{error} ? $answer->{error} : $answer->{invalid};
		return $done->({ unreachable => $lost }) if defined $lost;
		return $onAnswer->($answer);
	}, sub { $done->({ failed => $_[0] }) });
}

sub _songs {
	my ($answer) = @_;

	if ($answer->{status} != 200) {
		main::INFOLOG && $log->is_info && $log->info("netease: search returned HTTP $answer->{status}");
		return [];
	}
	my $payload = ref $answer->{data} eq 'HASH' ? $answer->{data} : {};
	# A blocked search still answers 200, with an error code or an encrypted result string.
	if (ref $payload->{result} ne 'HASH') {
		my $code = $payload->{code};
		main::INFOLOG && $log->is_info
			&& $log->info('netease: search answered without a song list (code ' . (defined $code ? $code : 'none') . ')');
		return [];
	}
	my $songs = $payload->{result}{songs};
	return ref $songs eq 'ARRAY' ? $songs : [];
}

sub _pick {
	my ($songs, $query) = @_;

	my ($artist, $title, $duration) = @{$query}{qw(artist title duration)};
	my @matches;
	for my $song (@$songs) {
		next if ref $song ne 'HASH' || !truthy($song->{id});

		my $credits = ref $song->{ar} eq 'ARRAY' ? $song->{ar} : [];
		my @names   = grep { truthy($_) } map { $_->{name} } grep { ref eq 'HASH' } @$credits;
		push @names, join ' / ', @names if @names > 1;

		my $millis = $song->{dt};
		my %meta = (
			id       => $song->{id},
			title    => $song->{name},
			album    => ref $song->{al} eq 'HASH' ? $song->{al}{name} : undef,
			duration => defined $millis && !ref $millis && isNumber($millis) && $millis > 0 ? $millis / 1000 : undef,
		);
		push @matches, \%meta if grep { matchesRequest({ %meta, artist => $_ }, $artist, $title, $duration) } @names;
	}
	return (byLength(\@matches, seconds($duration)))[0];
}

sub _lyric {
	my ($song, $done) = @_;

	return _request($done, 'song/lyric', [id => $song->{id}, lv => 1, kv => 1, tv => -1], sub {
		my ($answer) = @_;

		main::INFOLOG && $answer->{status} != 200 && $log->is_info
			&& $log->info("netease: lyrics of song $song->{id} returned HTTP $answer->{status}");

		my $text = _text($answer->{data});
		if ($text eq '') {
			main::INFOLOG && $log->is_info
				&& $log->info("netease: song $song->{id} (" . lengthLabel($song->{duration}) . ') has no lyrics');
			return $done->({});
		}
		my $timed = $text =~ /^\[\d+:\d{2}/m;
		return $done->({ found => { lyrics => $timed ? undef : $text, synced => $timed ? $text : undef } });
	});
}

sub _text {
	my ($data) = @_;

	my $lrc  = ref $data eq 'HASH' ? $data->{lrc} : undef;
	my $text = ref $lrc eq 'HASH' ? $lrc->{lyric} : undef;
	return '' if !defined $text || ref $text || isNumber($text);
	return strip(join "\n", grep { strip($_) !~ $CREDIT } splitLines(strip($text)));
}

1;

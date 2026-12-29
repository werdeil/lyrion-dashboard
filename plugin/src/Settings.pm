package Plugins::LyrionDashboard::Settings;

use strict;
use warnings;

use base qw(Slim::Web::Settings);

use Slim::Utils::Prefs;

my $prefs = preferences('plugin.lyriondashboard');

my @PLAY_COUNTS_SOURCES = qw(auto lyrion);
my @LYRICS_PROVIDERS    = ('lrclib,netease', 'netease,lrclib', 'lrclib', 'netease', '');

$prefs->setValidate({ validator => _oneOf(@PLAY_COUNTS_SOURCES) }, 'playCountsSource');
$prefs->setValidate({ validator => _oneOf(@LYRICS_PROVIDERS) },    'lyricsProviders');
$prefs->setValidate({ validator => _between(1, 60) },              'lrclibTimeout');
$prefs->setValidate({ validator => _between(0, 86400) },           'pauseTimeout');
$prefs->setValidate({ validator => _between(0, 30) },              'durationTolerance');

sub name {
	return Slim::Web::HTTP::CSRF->protectName('PLUGIN_LYRIONDASHBOARD');
}

sub page {
	return Slim::Web::HTTP::CSRF->protectURI('plugins/LyrionDashboard/settings/basic.html');
}

sub prefs {
	return ($prefs, qw(playCountsSource lyricsProviders durationTolerance lrclibTimeout pauseTimeout));
}

sub _oneOf {
	my %allowed = map { $_ => 1 } @_;
	return sub { defined $_[1] && $allowed{ $_[1] } };
}

sub _between {
	my ($low, $high) = @_;
	return sub { defined $_[1] && $_[1] =~ /^[0-9]{1,9}\z/ && $_[1] >= $low && $_[1] <= $high };
}

1;

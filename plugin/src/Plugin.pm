package Plugins::LyrionDashboard::Plugin;

use strict;
use warnings;

use base qw(Slim::Plugin::Base);

use Slim::Utils::Log;
use Slim::Utils::Prefs;

my $log = Slim::Utils::Log->addLogCategory({
	category     => 'plugin.lyriondashboard',
	defaultLevel => 'WARN',
	description  => 'PLUGIN_LYRIONDASHBOARD',
});

my $prefs = preferences('plugin.lyriondashboard');

$prefs->init({
	playCountsSource  => 'auto',
	lyricsProviders   => 'lrclib,netease',
	lrclibTimeout     => 15,
	pauseTimeout      => 300,
	durationTolerance => 3,
});

sub initPlugin {
	my $class = shift;

	$class->SUPER::initPlugin(@_);

	return if main::SCANNER || !main::WEBUI;

	require Plugins::LyrionDashboard::Settings;
	Plugins::LyrionDashboard::Settings->new;

	require Plugins::LyrionDashboard::NowPlaying;
	Plugins::LyrionDashboard::NowPlaying->init;

	require Plugins::LyrionDashboard::Library;
	Plugins::LyrionDashboard::Library->init;

	require Plugins::LyrionDashboard::Routes;
	Plugins::LyrionDashboard::Routes->init;

	return;
}

sub shutdownPlugin {
	Plugins::LyrionDashboard::NowPlaying->shutdown if Plugins::LyrionDashboard::NowPlaying->can('shutdown');
	Plugins::LyrionDashboard::Library->shutdown    if Plugins::LyrionDashboard::Library->can('shutdown');
	return;
}

sub webPages {
	my $class = shift;
	Slim::Web::Pages->addPageLinks('plugins', { $class->getDisplayName => '/dashboard/' });
	return;
}

sub version {
	my $class = shift;
	return $class->_pluginDataFor('version');
}

1;

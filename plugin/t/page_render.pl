#!/usr/bin/perl
# Helper of page_test.py: page_render.pl {lib directory holding Plugins/LyrionDashboard}, JSON jobs on stdin.
use strict;
use warnings;

use Config;

BEGIN {
	my ($lib) = @ARGV;
	unshift @INC, $lib;
	(my $arch = $Config{archname}) =~ s/^i[3456]86-/i386-/;
	$arch =~ s/gnu-//;
	my ($version) = $Config{version} =~ /^([0-9]+\.[0-9]+)/;
	push @INC, map { "$ENV{LYRION_SOURCE}/$_" } "CPAN/arch/$version/$arch", "CPAN/arch/$version", qw(lib CPAN) if $ENV{LYRION_SOURCE};

	package Slim::Utils::PluginManager;
	$INC{'Slim/Utils/PluginManager.pm'} = __FILE__;
	our $material = 0;
	sub isEnabled { return $_[1] eq 'Plugins::MaterialSkin::Plugin' && $material }
}

use JSON::XS ();

use Plugins::LyrionDashboard::I18N;
use Plugins::LyrionDashboard::Page;

my $jobs = JSON::XS->new->utf8->decode(do { local $/ = undef; <STDIN> });
my @answers;
for my $job (@$jobs) {
	if (exists $job->{pick}) {
		push @answers, Plugins::LyrionDashboard::I18N->pick($job->{pick});
		next;
	}
	$Slim::Utils::PluginManager::material = $job->{material};
	my $html = Plugins::LyrionDashboard::Page->render($job->{language}, $job->{stats});
	utf8::decode(my $text = $$html);
	push @answers, $text;
}
print JSON::XS->new->ascii->encode(\@answers);

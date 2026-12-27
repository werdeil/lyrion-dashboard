package Plugins::LyrionDashboard::RateLimit;

use strict;
use warnings;

use Time::HiRes ();

sub limiter {
	my ($class, $limit, $window) = @_;
	return bless { limit => $limit, window => $window, hits => {} }, "${class}::Limiter";
}

sub cooldown {
	my ($class, $interval) = @_;
	return bless { interval => $interval, last => {} }, "${class}::Cooldown";
}

package Plugins::LyrionDashboard::RateLimit::Limiter;

sub allow {
	my ($self, $key) = @_;

	my $now    = Time::HiRes::time();
	my $cutoff = $now - $self->{window};
	my $all    = $self->{hits};
	delete @$all{ grep { $all->{$_}[-1] <= $cutoff } keys %$all };

	my @hits  = grep { $_ > $cutoff } @{ $all->{$key} || [] };
	my $allow = @hits < $self->{limit};
	push @hits, $now if $allow;
	$all->{$key} = \@hits;
	return $allow ? 1 : 0;
}

package Plugins::LyrionDashboard::RateLimit::Cooldown;

sub allow {
	my ($self, $key) = @_;

	my $now    = Time::HiRes::time();
	my $cutoff = $now - $self->{interval};
	my $last   = $self->{last};
	delete @$last{ grep { $last->{$_} <= $cutoff } keys %$last };

	return 0 if exists $last->{$key};
	$last->{$key} = $now;
	return 1;
}

sub remaining {
	my ($self, $key) = @_;
	my $left = $self->{interval} - (Time::HiRes::time() - ($self->{last}{$key} || 0));
	return $left > 0 ? $left : 0;
}

1;

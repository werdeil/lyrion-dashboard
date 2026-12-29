package Plugins::LyrionDashboard::Lyrics::Cache;

use strict;
use warnings;

# Lives in the memory of the music server, and the key includes client-supplied fields.
our $MAX_ENTRIES = 200;

my %entries;
my $uses = 0;

sub now { return time }

sub get {
	my ($class, $key) = @_;

	my $entry = $entries{$key} or return;
	if ($entry->{expiresAt} <= $class->now) {
		delete $entries{$key};
		return;
	}
	$entry->{used} = ++$uses;
	return $entry->{value};
}

sub set {
	my ($class, $key, $value, $ttl) = @_;

	my $now = $class->now;
	delete $entries{$key};
	delete @entries{ grep { $entries{$_}{expiresAt} <= $now } keys %entries };

	my $excess = keys(%entries) - $MAX_ENTRIES + 1;
	if ($excess > 0) {
		my @oldest = sort { $entries{$a}{used} <=> $entries{$b}{used} } keys %entries;
		delete @entries{ @oldest[0 .. $excess - 1] };
	}
	$entries{$key} = { value => $value, expiresAt => $now + $ttl, used => ++$uses };
	return;
}

sub size { return scalar keys %entries }

sub clear {
	%entries = ();
	return;
}

1;

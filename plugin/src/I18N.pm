package Plugins::LyrionDashboard::I18N;

use strict;
use warnings;

use Plugins::LyrionDashboard::I18NData;

use constant DEFAULT_LANG => 'en';

my @SUPPORTED = qw(fr en);

# pick($class, $acceptLanguage): 'fr' or 'en', an exact tag winning over a
# region of it whatever their weights, as werkzeug's best_match does.
sub pick {
	my ($class, $acceptLanguage) = @_;

	my @accepted = _parse($acceptLanguage);
	return _best(@accepted)
		|| _best(map { [ (split /[_-]/, $_->[0], 2)[0], $_->[1] ] } @accepted)
		|| DEFAULT_LANG;
}

# table($class, $lang): the UI strings of $lang as a hashref shared by all callers.
sub table {
	my ($class, $lang) = @_;
	return $Plugins::LyrionDashboard::I18NData::TRANSLATIONS{$lang};
}

sub _parse {
	my ($header) = @_;

	my @accepted;
	for my $item (split /,/, defined $header ? $header : '') {
		my ($tag, @options) = split /[ \t]*;[ \t]*/, $item;
		$tag = '' if !defined $tag;
		$tag =~ s/^[ \t]+|[ \t]+\z//g;
		next if $tag eq '';

		my $quality = 1;
		for my $option (@options) {
			my ($name, $value) = $option =~ /^([^\s=]+)=([^\s"]+)/ or next;
			if (lc $name eq 'q') { $quality = $value }
			else                 { $tag .= "; $option" }
		}
		next if $quality !~ /^[0-9]+(?:\.[0-9]+)?\z/ || $quality > 1;
		push @accepted, [ lc $tag, $quality ];
	}
	return @accepted;
}

sub _best {
	my (@accepted) = @_;

	my ($best, $bestQuality, $bestExact) = (undef, 0, 0);
	for my $lang (@SUPPORTED) {
		my ($match) = sort { ($b->[0] ne '*') <=> ($a->[0] ne '*') || $b->[1] <=> $a->[1] }
			grep { $_->[0] eq '*' || $_->[0] eq $lang } @accepted;
		next if !$match || $match->[1] <= 0 || $match->[1] < $bestQuality;

		my $exact = $match->[0] ne '*' ? 1 : 0;
		($best, $bestQuality, $bestExact) = ($lang, $match->[1], $exact)
			if $match->[1] > $bestQuality || $exact > $bestExact;
	}
	return $best;
}

1;

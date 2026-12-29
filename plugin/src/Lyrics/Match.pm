package Plugins::LyrionDashboard::Lyrics::Match;

use strict;
use warnings;

use B ();
use Exporter qw(import);
use Unicode::Normalize ();

use Slim::Utils::Prefs;

our @EXPORT_OK = qw(
	artistsMatch byLength durationClose dropArticle foldName isNumber lengthLabel matchesRequest normalize
	seconds splitLines strip truthy
);

my $prefs = preferences('plugin.lyriondashboard');

# Python's \w and \s, whose sets differ from Perl's; its caseless "i" also covers the Turkish ones.
my $WORD    = qr/[\p{L}\p{N}_]/;
my $SPACE   = qr/[\s\x0b\x1c-\x1f\x85\xa0]/;
my $I       = qr/[iI\x{130}\x{131}]/;
my $FEAT    = qr/(?<!$WORD)(?:feat|ft|featur${I}ng)(?!$WORD)/i;
my $ARTICLE = qr/^(?:the|an?|le|la|les|l|un|une|des|el|los|las|${I}l|der|d${I}e|das)(?!$WORD)(?:'|$SPACE)+/i;

# JSON::XS keeps the type of a value in its scalar flags; do not stringify one in place.
sub isNumber {
	my $flags = B::svref_2object(\$_[0])->FLAGS;
	return ($flags & (B::SVp_IOK() | B::SVp_NOK())) && !($flags & B::SVp_POK()) ? 1 : 0;
}

# Truth as Python sees it: "0" is true, an empty list is not.
sub truthy {
	my ($value) = @_;
	return 0 if !defined $value;
	return @$value ? 1 : 0 if ref $value eq 'ARRAY';
	return %$value ? 1 : 0 if ref $value eq 'HASH';
	return $value  ? 1 : 0 if ref $value;
	return isNumber($value) ? ($value != 0 ? 1 : 0) : length $value ? 1 : 0;
}

sub strip {
	my ($text) = @_;
	utf8::upgrade($text);
	$text =~ s/^$SPACE+//;
	$text =~ s/$SPACE+\z//;
	return $text;
}

# Python's str.splitlines.
sub splitLines {
	my ($text) = @_;
	return split /\r\n|[\n\r\x0b\x0c\x1c-\x1e\x85\x{2028}\x{2029}]/, $text;
}

=head2 seconds( $duration )

A duration in seconds with its fraction, or undef when it is unknown or not one. A number 0 is unknown, a "0" is 0.

=cut

sub seconds {
	my ($duration) = @_;

	return undef if ref $duration || !truthy($duration);
	return $duration + 0 if isNumber($duration);

	my $text = strip($duration);
	$text =~ s/(?<=[0-9])_(?=[0-9])//g;
	return $text + 0 if $text =~ /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\z/;
	return ($1 eq '-' ? -1 : 1) * 9**9**9 if $text =~ /^([+-]?)inf(?:inity)?\z/i;
	return 9**9**9 - 9**9**9 if $text =~ /^[+-]?nan\z/i;
	return undef;
}

sub lengthLabel {
	my $seconds = seconds($_[0]);
	return defined $seconds ? int($seconds) . 's' : 'length unknown';
}

sub _gap {
	my ($candidate, $seconds) = @_;
	my $length = seconds($candidate->{duration});
	return defined $seconds && defined $length ? abs($length - $seconds) : undef;
}

=head2 durationClose( \%candidate, $seconds )

True when the candidate's own duration allows it to be the same recording, which an unknown length does.
C<durationTolerance> is how far it may drift, in seconds.

=cut

sub durationClose {
	my $gap = _gap(@_);
	return !defined $gap || $gap <= $prefs->get('durationTolerance');
}

=head2 byLength( \@candidates, $seconds )

The candidates by nearness to the requested length, unknown lengths last, ties in their given order.

=cut

sub byLength {
	my ($candidates, $seconds) = @_;

	my @gaps = map { my $gap = _gap($_, $seconds); defined $gap ? $gap : 9**9**9 } @$candidates;
	return map { $candidates->[$_] } sort { $gaps[$a] <=> $gaps[$b] || $a <=> $b } 0 .. $#gaps;
}

sub _lower {
	my ($text) = @_;
	# Perl's lc has no word-final sigma.
	$text =~ s/(\p{Cased}\p{Case_Ignorable}*)\x{3a3}(?!\p{Case_Ignorable}*\p{Cased})/$1\x{3c2}/g if index($text, "\x{3a3}") >= 0;
	return lc $text;
}

=head2 normalize( $text )

The comparable core of a title or artist: accents stripped, lower-cased, parenthetical qualifiers and
"feat." credits removed, punctuation collapsed.

=cut

sub normalize {
	my ($text) = @_;

	return '' if !truthy($text);
	utf8::upgrade($text);
	$text = Unicode::Normalize::NFKD($text);
	$text = join '', grep { !Unicode::Normalize::getCombinClass(ord) } split //, $text;
	$text = _lower($text);
	$text =~ s/[\(\[\{].*?[\)\]\}]/ /g;
	$text =~ s/$FEAT.*/ /g;
	$text =~ s/[^\p{L}\p{N}]+/ /g;
	$text =~ s/^ | \z//g;
	return $text;
}

sub dropArticle {
	my ($text) = @_;
	return $text if !defined $text;
	utf8::upgrade($text);
	$text =~ s/$ARTICLE//;
	return $text;
}

sub foldName {
	my ($text) = @_;
	return join ' ', map { length > 3 && /s\z/ ? substr($_, 0, -1) : $_ } split / /, dropArticle(normalize($text));
}

sub _samePerson {
	my ($asked, $got) = @_;
	my ($shorter, $longer) = sort { @$a <=> @$b } [split / /, $asked], [split / /, $got];
	return @$shorter && "@{$longer}[-@$shorter .. -1]" eq "@$shorter";
}

sub _creditedNames {
	my ($credit) = @_;
	return if !truthy($credit);
	utf8::upgrade($credit);
	return grep { length } map { foldName($_) } split /$SPACE*(?:[\/,;&]|$FEAT\.?)$SPACE*/, $credit;
}

=head2 artistsMatch( $asked, $got )

True when the credit $got names everyone $asked names: equal once folded, or each name of $asked matching a
different name of $got in full or by surname alone.

=cut

sub artistsMatch {
	my ($asked, $got) = @_;

	return 1 if foldName($asked) eq foldName($got);
	my @wanted  = _creditedNames($asked);
	my @offered = _creditedNames($got);
	for my $name (@wanted) {
		my ($same) = grep { _samePerson($name, $offered[$_]) } 0 .. $#offered;
		return 0 if !defined $same;
		splice @offered, $same, 1;
	}
	return @wanted ? 1 : 0;
}

=head2 matchesRequest( \%meta, $artist, $title, $duration )

True when a search hit (artist, title, duration) is the requested track.

=cut

sub matchesRequest {
	my ($meta, $artist, $title, $duration) = @_;

	return 0 if foldName($meta->{title}) ne foldName($title);
	return 0 if !artistsMatch($artist, $meta->{artist});
	return durationClose($meta, seconds($duration)) ? 1 : 0;
}

1;

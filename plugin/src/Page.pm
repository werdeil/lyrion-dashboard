package Plugins::LyrionDashboard::Page;

use strict;
use warnings;

use Encode qw(encode);
use File::Basename qw(dirname);
use File::Spec::Functions qw(catdir);
use JSON::XS ();
use Template;

use Slim::Utils::PluginManager;

use Plugins::LyrionDashboard::I18N;

use constant UNKNOWN => "\x{2014}";

my $json = JSON::XS->new->ascii->canonical->allow_nonref;
my %HTML = ('&' => '&amp;', '<' => '&lt;', '>' => '&gt;', '"' => '&quot;', q{'} => '&#39;');

my $template;

# render($class, $acceptLanguage, $stats): the page as a reference to its UTF-8 bytes.
# An undef $stats renders every figure as a dash. Dies when the template fails.
sub render {
	my ($class, $acceptLanguage, $stats) = @_;

	# Not one of the skin manager's templates: the page is the same under every skin.
	$template ||= Template->new({
		INCLUDE_PATH => catdir(dirname(__FILE__), 'templates'),
		ENCODING     => 'utf8',
	}) || die Template->error;

	my $lang = Plugins::LyrionDashboard::I18N->pick($acceptLanguage);
	my $html = '';
	$template->process('nowplaying.tt', {
		lang      => $lang,
		t         => Plugins::LyrionDashboard::I18N->table($lang),
		stats     => $stats || {},
		lyrionUrl => _lyrionUrl(),
		text      => \&_text,
		json      => \&_json,
	}, \$html) || die $template->error;

	$html = encode('UTF-8', $html);
	return \$html;
}

sub _lyrionUrl {
	return Slim::Utils::PluginManager->isEnabled('Plugins::MaterialSkin::Plugin') ? '../material/' : '../';
}

# Template Toolkit hands an undefined value over as an empty string.
sub _text {
	my ($value) = @_;
	$value = UNKNOWN if !defined $value || $value eq '';
	$value =~ s/([&<>"'])/$HTML{$1}/g;
	return $value;
}

sub _json {
	my ($value) = @_;
	my $encoded = $json->encode(ref $value ? $value : undef);
	$encoded =~ s/([<>&'])/sprintf '\\u%04x', ord $1/ge;
	return $encoded;
}

1;

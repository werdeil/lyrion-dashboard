package Plugins::LyrionDashboard::Lyrics::HTTP;

use strict;
use warnings;

use Encode qw(decode);
use JSON::XS ();
use Time::HiRes ();
use URI::Escape qw(uri_escape_utf8);

use Slim::Networking::SimpleAsyncHTTP;
use Slim::Utils::Timers;

use constant GRACE => 5;

my $json = JSON::XS->new->allow_nonref;

=head2 getJSON( $class, \%request, $onAnswer, $onDie )

GET a JSON document without blocking; the request holds url, query (ordered pairs), headers and timeout.

$onAnswer is called once with { error } when no complete answer came, else with { status } and, on a 200,
either data or invalid (the parse error). Whatever $onAnswer throws goes to $onDie.

=cut

sub getJSON {
	my ($class, $request, $onAnswer, $onDie) = @_;

	my $call = {};
	$call->{settle} = sub {
		my ($answer) = @_;
		my $settle = delete $call->{settle} or return;
		Slim::Utils::Timers::killTimers($call, \&_abandon);
		my $http = delete $call->{http};
		$http->release if $http;
		eval { $onAnswer->($answer); 1 } or $onDie->("$@");
		return;
	};
	my $settle = sub { $call->{settle}->(@_) if $call->{settle} };

	my $url = $request->{url} . '?' . _queryString($request->{query});

	# Slim::Networking::Async::HTTP would silently fall back to plain http on port 80.
	if ($url =~ /^https:/i && !Slim::Networking::SimpleAsyncHTTP->hasSSL) {
		return $settle->({ error => 'IO::Socket::SSL is not installed' });
	}

	# Lyrion's client has no timer left once part of the headers has arrived, and loops if the peer closes then.
	my $started = Time::HiRes::time();
	Slim::Utils::Timers::setTimer($call, $started + $request->{timeout} + GRACE, \&_abandon);

	eval {
		$call->{http} = Plugins::LyrionDashboard::Lyrics::HTTP::Client->new(
			sub { $settle->(_answer($_[0], $request, Time::HiRes::time() - $started)) },
			sub {
				my ($http, $error, $response) = @_;
				my $status = $response ? $response->code : 0;
				$settle->($status >= 400 ? { status => $status } : { error => $error || 'connection failed' });
			},
			{ timeout => $request->{timeout} },
		);
		$call->{http}->get($url, %{ $request->{headers} });
		1;
	} or $settle->({ error => "$@" });
	return;
}

sub _abandon {
	my ($call) = @_;
	$call->{settle}->({ error => 'timed out' }) if $call->{settle};
	return;
}

sub _queryString {
	my ($pairs) = @_;

	my @parts = map { my $part = uri_escape_utf8("$_", '^A-Za-z0-9_.~ -'); $part =~ tr/ /+/; $part } @$pairs;
	my @fields;
	while (my ($key, $value) = splice @parts, 0, 2) {
		push @fields, "$key=$value";
	}
	return join '&', @fields;
}

sub _answer {
	my ($http, $request, $elapsed) = @_;

	my $status = $http->code;
	return { status => $status } if $status != 200;

	my $data;
	return { status => $status, data => $data } if eval { $data = $json->decode(decode('UTF-8', $http->content)); 1 };
	my $reason = "$@";
	return { error => 'truncated answer' } if _truncated($http, $request, $elapsed);
	return { status => $status, invalid => $reason };
}

# Lyrion's client hands over whatever arrived before a timeout or a dropped connection.
sub _truncated {
	my ($http, $request, $elapsed) = @_;

	my $headers = $http->headers;
	return 1 if ($headers->header('Content-Encoding') || 'identity') ne 'identity';
	my $expected = $headers->header('Content-Length');
	return defined $expected ? length($http->content) < $expected : $elapsed >= $request->{timeout};
}

# SimpleAsyncHTTP, but with a hold on its connection.
package Plugins::LyrionDashboard::Lyrics::HTTP::Client;

use base qw(Slim::Networking::SimpleAsyncHTTP);

use Slim::Networking::Async::HTTP;

sub _createHTTPRequest {
	my $self = shift;

	my ($request, $timeout) = Slim::Networking::SimpleHTTP::Base::_createHTTPRequest($self, @_);
	return if !$request;

	my $connection = $self->_params->{connection} = Slim::Networking::Async::HTTP->new($self->_params);
	$connection->send_request({
		request     => $request,
		Timeout     => $timeout,
		onError     => \&Slim::Networking::SimpleAsyncHTTP::onError,
		onBody      => \&Slim::Networking::SimpleAsyncHTTP::onBody,
		passthrough => [$self],
	});
	return;
}

=head2 release()

Close the connection if it is still open.

=cut

sub release {
	my ($self) = @_;

	my $connection = delete $self->_params->{connection} or return;
	my $socket = $connection->socket or return;
	Slim::Utils::Timers::killTimers($socket, \&Slim::Networking::Async::HTTP::_http_read_timeout);
	$connection->disconnect;
	return;
}

1;

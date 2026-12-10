"""Block service connections while permitting an explicitly owned gallery fixture."""
from contextlib import ExitStack, contextmanager
import socket
from threading import RLock
from unittest.mock import patch
import weakref


# Capture the real functions once so nested runner tests cannot bypass an outer
# guard or accidentally recurse through a previously patched wrapper.
_CREATE_CONNECTION = socket.create_connection
_CONNECT = socket.socket.connect
_CONNECT_EX = socket.socket.connect_ex
_FIXTURES = weakref.WeakSet()
_LOCK = RLock()


def reject_network(*_args, **_kwargs):
    raise AssertionError("Tests must use a fake client; live network access is disabled")


@contextmanager
def gallery_fixture(server):
    """Permit only this listening GalleryServer, until its test cleanup finishes."""
    from serverless.cloud_benchmark.review_gallery import GalleryServer

    if not isinstance(server, GalleryServer):
        raise ValueError("Only the test-owned GalleryServer fixture may be registered")
    listener = server.socket
    if (listener.family != socket.AF_INET or listener.type != socket.SOCK_STREAM
            or listener.getsockname() != ('127.0.0.1', server.server_port)
            or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)):
        raise ValueError("Gallery fixture must be listening on its assigned IPv4 loopback port")
    with _LOCK:
        _FIXTURES.add(listener)
    try:
        yield
    finally:
        with _LOCK:
            _FIXTURES.discard(listener)


def _allowed(address, connection=None):
    # Literal IPv4 only: do not resolve hostnames, allow a loopback subnet, or
    # exempt another loopback service merely because it is on this machine.
    if (not isinstance(address, tuple) or len(address) != 2
            or address[0] != '127.0.0.1' or type(address[1]) is not int):
        return False
    if connection is not None and (connection.family != socket.AF_INET
                                    or connection.type != socket.SOCK_STREAM):
        return False
    with _LOCK:
        for listener in tuple(_FIXTURES):
            try:
                if (listener.fileno() >= 0 and listener.getsockname() == address
                        and listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)):
                    return True
            except OSError:
                pass  # A closed listener must never leave its port allowlisted.
    return False


@contextmanager
def offline_network():
    """Keep all outbound connects blocked except registered live gallery fixtures."""
    def create_connection(address, *args, **kwargs):
        if not _allowed(address):
            reject_network()
        return _CREATE_CONNECTION(address, *args, **kwargs)

    def connect(connection, address):
        if not _allowed(address, connection):
            reject_network()
        return _CONNECT(connection, address)

    def connect_ex(connection, address):
        if not _allowed(address, connection):
            reject_network()
        return _CONNECT_EX(connection, address)

    with ExitStack() as stack:
        stack.enter_context(patch.object(socket, 'create_connection', create_connection))
        stack.enter_context(patch.object(socket.socket, 'connect', connect))
        stack.enter_context(patch.object(socket.socket, 'connect_ex', connect_ex))
        yield

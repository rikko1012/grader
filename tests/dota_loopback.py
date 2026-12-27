"""Local 700-client tests only. Never resend a request or retry an HTTP status."""
import time


def initial_connect(connection, member, refused):
    if connection.host != "127.0.0.1" or connection.sock is not None:
        raise ValueError("initial localhost connection required")
    # Windows can reject a socket during the initial burst, before any
    # request bytes are sent. Keep the wait in the measured test duration.
    for attempt in range(6):
        try:
            connection.connect()
            return
        except ConnectionRefusedError as exc:
            if getattr(exc, "winerror", None) != 10061 or attempt == 5:
                raise
            refused.append(member)
            time.sleep(0.25 * (attempt + 1))

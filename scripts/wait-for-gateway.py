"""Wait for the local Gateway to serve HTTP after its ASGI startup completes."""

import http.client
import sys
import time


def wait_for_gateway(port: int, timeout: int) -> bool:
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        connection = http.client.HTTPConnection(
            "127.0.0.1", port, timeout=min(1, remaining)
        )
        try:
            connection.request("GET", "/health")
            if connection.getresponse().status == 200:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(max(0, min(0.25, deadline - time.monotonic())))
    return False


if __name__ == "__main__":
    port, timeout = map(int, sys.argv[1:])
    if not wait_for_gateway(port, timeout):
        print(
            f"Gateway did not return HTTP 200 from /health on port {port} after {timeout}s.",
            file=sys.stderr,
        )
        sys.exit(1)

"""Run on the Docker host against the production stack."""

import socket
from urllib.request import urlopen

UNFINISHED_LOGIN = (
    b"POST /api/v1/auth/login/ HTTP/1.1\r\n"
    b"Host: 127.0.0.1\r\n"
    b"Content-Type: application/json\r\n"
    b"Content-Length: 100\r\n\r\n"
)

# Each request waits for its body, the way a chat stream waits for the model.
# There are more of them than web processes.
clients = [socket.create_connection(("127.0.0.1", 8000), timeout=5) for _ in range(6)]
for client in clients:
    client.sendall(UNFINISHED_LOGIN)

with urlopen("http://127.0.0.1:8000/api/v1/health/", timeout=5) as response:
    assert response.status == 200

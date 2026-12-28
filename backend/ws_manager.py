from fastapi import WebSocket

SIGNED_OUT = 4401   # close code that tells the dashboard to show the login page

# Whose events a browser gets, and whose an event is: a user's id, DEMO_FEED, or None.
# A browser with None gets everything (accounts are off). An event with None has no owner.
Feed = int | str | None
DEMO_FEED = "demo"


class ConnectionManager:
    """Keeps track of connected browsers and pushes messages to them."""

    def __init__(self) -> None:
        # browser -> (the feed it watches, its session if it is signed in)
        self._connections: dict[WebSocket, tuple[Feed, str | None]] = {}

    @property
    def count(self) -> int:
        return len(self._connections)

    async def connect(self, websocket: WebSocket, feed: Feed = None,
                      session: str | None = None) -> None:
        await websocket.accept()
        self._connections[websocket] = (feed, session)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.pop(websocket, None)

    async def broadcast(self, message: dict, feed: Feed) -> None:
        """Send a JSON message to every client that watches this feed.

        A client that has gone away is dropped quietly, so one dead browser
        tab can never make an incoming event fail.
        """
        for websocket, (watching, _) in list(self._connections.items()):
            if watching is not None and watching != feed:
                continue
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(websocket)

    async def close_session(self, session: str) -> None:
        """Disconnect every tab that belongs to a session that has signed out."""
        for websocket, (_, owner) in list(self._connections.items()):
            if owner != session:
                continue
            self.disconnect(websocket)
            try:
                await websocket.close(code=SIGNED_OUT)
            except Exception:
                pass    # already gone


manager = ConnectionManager()   # shared by main.py and accounts.py

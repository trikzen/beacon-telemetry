"""USB bridge for beacon-telemetry.

Reads JSON lines that a board prints over its USB cable and sends each one to Beacon as a
normal event, marked as USB. The board needs no Wi-Fi. This computer does the sending, so
it has to stay on.

Setup:
    pip install pyserial
    Upload examples/beacon_usb to an ESP32, then close the Arduino Serial Monitor, because
    only one program can use the port at a time.

Examples:
    python usb_bridge.py                            # finds the board, sends to localhost
    python usb_bridge.py --port COM5 --key bk_...   # a chosen port and a device key
    python usb_bridge.py --url https://YOUR-SERVER/events --key bk_...

To keep the key out of your command history:  $env:BEACON_API_KEY = "bk_..."  in PowerShell
"""

import argparse
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    raise SystemExit("This script needs pyserial. Install it with: pip install pyserial")

MAX_WAITING = 1000   # readings kept while Beacon can't be reached; after that the oldest go
RETRY_S = 2

HINTS = {
    401: "the server wants an API key. Pass --key bk_... (or set BEACON_API_KEY).",
    403: "the key must belong to this board. DEVICE_ID in the sketch has to match the name in Beacon.",
}


def find_port() -> str:
    """The only USB serial port on this computer. Stops with a list if there isn't exactly one."""
    ports = [port for port in list_ports.comports() if port.vid is not None]
    if len(ports) == 1:
        return ports[0].device
    if not ports:
        raise SystemExit("No board found. Plug it in with a USB cable that carries data, not a charge-only one.")
    names = "\n".join(f"  {port.device}  {port.description}" for port in ports)
    raise SystemExit(f"Found several ports. Choose one with --port:\n{names}")


def _no_nan(name: str):
    raise ValueError(f"{name} is not valid JSON")


def parse_line(line: str) -> dict | None:
    """Turn one line from the board into an event, or None if it is ordinary text."""
    try:
        event = json.loads(line, parse_constant=_no_nan)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    event.setdefault("timestamp", time.time())   # a board without Wi-Fi doesn't know the time
    event["transport"] = "usb"
    return event


def read_board(port: str, baud: int, waiting: queue.Queue) -> None:
    """Read lines for ever and queue the events. Reconnects if the cable is unplugged."""
    problem = None
    while True:
        try:
            with serial.Serial(port, baud, timeout=1) as board:
                print(f"Listening to {port}.")
                problem = None
                buffer = b""
                while True:
                    buffer += board.read(board.in_waiting or 1)
                    *lines, buffer = buffer.split(b"\n")
                    buffer = buffer[-4096:]     # the wrong baud rate can mean no line ever ends
                    for raw in lines:
                        line = raw.decode("utf-8", errors="replace").strip()
                        event = parse_line(line)
                        if event is None:
                            if line:
                                print(f"[board] {line}")   # start-up messages and your own prints
                            continue
                        if waiting.full():
                            print("Too many readings waiting, so the oldest was dropped.")
                            try:
                                waiting.get_nowait()
                            except queue.Empty:
                                pass
                        waiting.put(event)
        except (serial.SerialException, OSError) as err:
            if str(err) != problem:
                problem = str(err)
                print(f"Can't read {port}: {err}\n"
                      "Is it plugged in, and is the Arduino Serial Monitor closed? Trying again...")
            time.sleep(RETRY_S)


def post_event(url: str, event: dict, key: str | None) -> tuple[int, str, int]:
    """POST one event. Returns (HTTP status, response body, seconds the server asks us to wait)."""
    headers = {"Content-Type": "application/json", "User-Agent": "beacon-usb-bridge"}
    if key:
        headers["X-API-Key"] = key
    request = urllib.request.Request(url, data=json.dumps(event).encode("utf-8"),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8"), 0
    except urllib.error.HTTPError as err:   # the server answered with 4xx/5xx
        wait = err.headers.get("Retry-After", "")
        return err.code, err.read().decode("utf-8", errors="replace"), int(wait) if wait.isdigit() else RETRY_S


def deliver(url: str, event: dict, key: str | None) -> None:
    """Send one event, trying again until the server takes it or refuses it for good."""
    name = f"[{event.get('device_id')} #{event.get('sequence')}]"
    problem = None
    while True:
        wait = RETRY_S
        try:
            status, body, wait = post_event(url, event, key)
        except OSError as err:              # URLError and timeouts are OSErrors too
            now = f"Can't reach {url}: {err}"
        else:
            if status == 200:
                print(f"{name} {json.dumps(event.get('data', {}))} -> accepted")
                return
            if status != 429 and status < 500:
                print(f"{name} -> refused with HTTP {status}: {HINTS.get(status, body[:300])}")
                return
            now = "Sending too fast for this key's limit" if status == 429 else f"Server error {status}"
        if now != problem:                  # say it once, not on every try
            problem = now
            print(f"{now}. Readings are kept while I try again...")
        time.sleep(wait)


def main() -> int:
    parser = argparse.ArgumentParser(description="Send readings from a USB board to Beacon.")
    parser.add_argument("--port", help="serial port, such as COM5 or /dev/ttyUSB0 (default: find it)")
    parser.add_argument("--baud", type=int, default=115200, help="must match the sketch (default: 115200)")
    parser.add_argument("--url", default="http://localhost:8000/events")
    parser.add_argument("--key", help="device key (default: the BEACON_API_KEY environment variable)")
    args = parser.parse_args()
    key = args.key or os.environ.get("BEACON_API_KEY") or None
    port = args.port or find_port()

    print(f"Sending to {args.url}. Ctrl+C to stop.")
    waiting: queue.Queue = queue.Queue(maxsize=MAX_WAITING)
    # Reading has its own thread, so a slow server never makes us miss lines from the board.
    threading.Thread(target=read_board, args=(port, args.baud, waiting), daemon=True).start()
    try:
        while True:
            try:
                event = waiting.get(timeout=0.5)    # a timeout, so Ctrl+C works on Windows
            except queue.Empty:
                continue
            deliver(args.url, event, key)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

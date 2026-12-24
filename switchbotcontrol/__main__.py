"""Start SwitchBot Control: python -m switchbotcontrol [--port 8080] [--data DIR] [--demo]"""
import argparse
import asyncio
import os
import signal
import socket
import threading
from pathlib import Path

from . import __version__
from .engine import Engine
from .store import Store
from .web import make_server


def own_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # sends nothing, only picks a route
            return probe.getsockname()[0]
        except OSError:
            return "localhost"


def default_data():
    if os.environ.get("SBC_DATA"):
        return os.environ["SBC_DATA"]
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return str(Path(base) / "switchbotcontrol")


def main():
    parser = argparse.ArgumentParser(prog="switchbotcontrol",
                                     description="Web control and workflows for SwitchBot Bots")
    parser.add_argument("--port", type=int, default=int(os.environ.get("SBC_PORT", 8080)))
    parser.add_argument("--bind", default=os.environ.get("SBC_BIND", "0.0.0.0"), help="address to listen on")
    parser.add_argument("--data", default=default_data(), help="folder for config.json and state.json")
    parser.add_argument("--demo", action="store_true", default=os.environ.get("SBC_DEMO") == "1",
                        help="pretend Bluetooth, to try the page without Bots")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.demo:
        from .demo import DemoDriver
        driver = DemoDriver()
    else:
        from . import bot as driver

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    store = Store(args.data)
    engine = Engine(store, driver)
    server = make_server(engine, loop, args.bind, args.port)
    threading.Thread(target=server.serve_forever, daemon=True, name="web").start()
    print(f"Data in {store.folder}" + (" (demo mode, no Bluetooth)" if args.demo else ""), flush=True)
    print(f"Open http://{own_address() if args.bind in ('0.0.0.0', '::') else args.bind}:{args.port}", flush=True)

    main_task = loop.create_task(engine.serve())
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, main_task.cancel)
    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError:
        pass
    finally:
        server.shutdown()
        print("Stopped", flush=True)


if __name__ == "__main__":
    main()

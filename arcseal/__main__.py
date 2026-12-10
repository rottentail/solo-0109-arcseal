import argparse
from pathlib import Path
import signal

from .server import Server
from .service import Service


def terminate(_signal, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="弧印持久写入签收服务")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8179)
    parser.add_argument("--volume", type=Path, default=Path(".arcseal-volume"))
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, terminate)
    service = Service(args.volume)
    try:
        with Server((args.bind, args.port), service) as server:
            print(f"arcseal ready {server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.close()


if __name__ == "__main__":
    main()

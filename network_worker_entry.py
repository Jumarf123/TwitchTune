"""Windows entry point for the RU network process."""
import sys

from network_route import run_network_worker

if __name__ == '__main__':
    sys.exit(run_network_worker(sys.argv[2]) if len(sys.argv) == 3 and sys.argv[1] == '--network-worker' else 1)

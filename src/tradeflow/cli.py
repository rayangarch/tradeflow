"""Command line interface: ``tradeflow demo | serve | init-db | eod``."""

from __future__ import annotations

import argparse
from datetime import date

from tradeflow.config import settings


def _cmd_demo(args: argparse.Namespace) -> None:
    from tradeflow.demo import run

    run(args.db)


def _seed(url: str) -> None:
    from tradeflow.db.base import init_db, make_engine, make_session_factory, session_scope
    from tradeflow.seed import seed_market_data, seed_reference_data

    engine = make_engine(url)
    init_db(engine)
    with session_scope(make_session_factory(engine)) as s:
        if seed_reference_data(s):
            seed_market_data(s)
            print("Seeded reference data and 2026 market data.")
        else:
            print("Database already contains data: seeding skipped.")


def _cmd_init_db(args: argparse.Namespace) -> None:
    from tradeflow.db.base import init_db, make_engine

    init_db(make_engine(args.db))
    print(f"Database ready: {args.db}")
    if args.seed:
        _seed(args.db)


def _cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from tradeflow.api.app import create_app

    if args.seed:
        _seed(args.db)
    uvicorn.run(create_app(args.db), host=args.host, port=args.port)


def _cmd_eod(args: argparse.Namespace) -> None:
    from dataclasses import asdict

    from tradeflow.db.base import init_db, make_engine, make_session_factory, session_scope
    from tradeflow.services.lifecycle_service import run_eod

    engine = make_engine(args.db)
    init_db(engine)
    with session_scope(make_session_factory(engine)) as s:
        print(asdict(run_eod(s, date.fromisoformat(args.date))))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tradeflow", description="Trade lifecycle management system")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="Run the end-to-end business scenario (in-memory database)")
    p.add_argument("--db", default="sqlite://")
    p.set_defaults(func=_cmd_demo)

    p = sub.add_parser("serve", help="Start the REST API")
    p.add_argument("--db", default=settings.database_url)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--seed", action="store_true", help="Load sample data if the database is empty")
    p.set_defaults(func=_cmd_serve)

    p = sub.add_parser("init-db", help="Create tables")
    p.add_argument("--db", default=settings.database_url)
    p.add_argument("--seed", action="store_true")
    p.set_defaults(func=_cmd_init_db)

    p = sub.add_parser("eod", help="Run the end-of-day batch for a date")
    p.add_argument("--db", default=settings.database_url)
    p.add_argument("--date", required=True, help="Business date, YYYY-MM-DD")
    p.set_defaults(func=_cmd_eod)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":  # pragma: no cover
    main()

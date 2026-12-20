from tradeflow.cli import main


def test_demo_runs_end_to_end(capsys):
    main(["demo"])
    out = capsys.readouterr().out
    assert "Positions and P&L as of 2026-12-18" in out
    assert "CONFIRMATION_MISMATCH" in out
    assert "MISSING_FIXING" not in out.split("Open exceptions")[1]  # resolved during the demo
    assert "Idempotency check: 0 fixings, 0 payments" in out


def test_init_db_seed_and_eod(tmp_path, capsys):
    db = f"sqlite:///{tmp_path / 'tf.db'}"
    main(["init-db", "--db", db, "--seed"])
    main(["init-db", "--db", db, "--seed"])
    main(["eod", "--db", db, "--date", "2026-06-01"])
    out = capsys.readouterr().out
    assert "Seeded reference data" in out
    assert "seeding skipped" in out
    assert "'business_date': datetime.date(2026, 6, 1)" in out

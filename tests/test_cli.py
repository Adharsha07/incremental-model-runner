from imr.cli import main


def test_dag(capsys):
    assert main(["dag"]) == 0
    out = capsys.readouterr().out
    assert "fct_orders" in out and "<- stg_orders" in out


def test_compile_incremental(capsys):
    assert main(["compile", "fct_orders", "--incremental"]) == 0
    assert "INTERVAL '6 hours'" in capsys.readouterr().out


def test_compile_unknown(capsys):
    assert main(["compile", "nope"]) == 2


def test_seed_run_test_cycle(tmp_path, capsys):
    db = str(tmp_path / "w.duckdb")
    assert main(["seed", "--db", db]) == 0
    assert main(["run", "--db", db]) == 0
    assert main(["test", "--db", db]) == 0
    assert "12 passed, 0 failed" in capsys.readouterr().out
    assert main(["seed", "--db", db, "--batch", "day2"]) == 0
    assert main(["run", "--db", db, "--select", "+fct_orders"]) == 0
    out = capsys.readouterr().out
    assert "fct_orders" in out and "incremental  incremental" in out
    assert main(["run", "--db", db, "--full-refresh"]) == 0


def test_test_command_fails_on_bad_data(tmp_path, capsys):
    import duckdb

    db = str(tmp_path / "w.duckdb")
    main(["seed", "--db", db])
    main(["run", "--db", db])
    con = duckdb.connect(db)
    con.execute("insert into analytics.fct_orders values (1, 1, 'lost', -5, now())")
    con.close()
    assert main(["test", "--db", db]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_project_error_exit_code(tmp_path, capsys):
    assert main(["dag", "--project", str(tmp_path)]) == 2
    assert "error:" in capsys.readouterr().err


def test_demo(capsys):
    assert main(["demo"]) == 0
    assert "Correctness check" in capsys.readouterr().out


def test_test_before_run_gives_clear_error(tmp_path, capsys):
    assert main(["test", "--db", str(tmp_path / "empty.duckdb")]) == 2
    assert "database error" in capsys.readouterr().err

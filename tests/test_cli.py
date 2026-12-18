from src.cli import main


def test_cli_flow(tmp_path, capsys):
    db = str(tmp_path / "g.sqlite")
    assert main(["seed", "--db", db, "--draft-status", "New"]) == 0
    assert main(["close-won", "--db", db, "--opportunity", "OPP-2001", "--today",
                 "2026-03-01", "--notify"]) == 0
    assert "created 3 draft goal(s)" in capsys.readouterr().out
    assert main(["goals", "--db", db, "--account", "ACC-001"]) == 0
    assert "#1 [New] Onboard all 40 drivers" in capsys.readouterr().out
    assert main(["review", "--db", db, "--goal", "1", "--activate", "--by", "csm.priya"]) == 0
    assert main(["report", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "activated: 1" in out and "1/2 (target met: False)" in out

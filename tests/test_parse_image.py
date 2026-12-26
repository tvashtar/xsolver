from __future__ import annotations

import json
from pathlib import Path

import pytest

from xsolver.parse_image import (
    GridValidationError,
    build_puzzle_from_clues,
    build_puzzle_from_grid_map,
    number_cells,
    parse_grid_map,
    reconstruct_from_clues,
    set_clues_from_json,
    validate_grid,
)


# --- parse_grid_map ---------------------------------------------------------


def test_parse_grid_map_accepts_w_and_b():
    text = """
    WWB
    BWW
    WBW
    """
    grid = parse_grid_map(text)
    assert grid == [
        [".", ".", "#"],
        ["#", ".", "."],
        [".", "#", "."],
    ]


def test_parse_grid_map_accepts_dot_and_hash():
    text = "..#\n#..\n.#."
    grid = parse_grid_map(text)
    assert grid == [
        [".", ".", "#"],
        ["#", ".", "."],
        [".", "#", "."],
    ]


def test_parse_grid_map_is_case_insensitive():
    text = "wwb\nbWw\nWbw"
    grid = parse_grid_map(text)
    assert grid[0] == [".", ".", "#"]
    assert grid[1] == ["#", ".", "."]


def test_parse_grid_map_rejects_unknown_chars():
    with pytest.raises(ValueError, match="unrecognized cell character"):
        parse_grid_map("WWZ")


def test_parse_grid_map_rejects_ragged_rows():
    with pytest.raises(ValueError, match="ragged"):
        parse_grid_map("WW\nWWW")


def test_parse_grid_map_rejects_empty_input():
    with pytest.raises(ValueError, match="empty"):
        parse_grid_map("\n   \n")


# --- number_cells / validate_grid ------------------------------------------


def test_number_cells_standard_case():
    grid = [
        [".", ".", ".", ".", "."],
        ["#", "#", ".", "#", "."],
        [".", ".", ".", ".", "."],
    ]
    numbered = number_cells(grid)
    assert numbered[0][0] == 1
    assert numbered[0][1] is None
    assert numbered[0][2] == 2
    assert numbered[0][3] is None
    assert numbered[0][4] == 3
    assert numbered[1][0] is None
    assert numbered[1][1] is None
    assert numbered[2][0] == 4


def test_number_cells_nothing_when_all_black():
    grid = [["#", "#"], ["#", "#"]]
    numbered = number_cells(grid)
    assert all(v is None for row in numbered for v in row)


def test_validate_grid_accepts_symmetric_standard_grid():
    rows = [
        '.............##',
        '.#.#.#.#.#.#.#.',
        '.....#.........',
        '.#.#.#.#.#.#.#.',
        '..........#....',
        '.###.#.#.#.#.#.',
        '.......#.......',
        '.#.#.#####.#.#.',
        '.......#.......',
        '.#.#.#.#.#.###.',
        '....#..........',
        '.#.#.#.#.#.#.#.',
        '.........#.....',
        '.#.#.#.#.#.#.#.',
        '##.............',
    ]
    assert validate_grid([list(r) for r in rows]) == []


def test_validate_grid_flags_asymmetric_grid():
    grid = [[".", ".", "."], [".", ".", "."], [".", ".", "#"]]
    probs = validate_grid(grid)
    assert any("symmetric" in p for p in probs)


def test_validate_grid_flags_two_letter_runs():
    grid = [
        [".", ".", "#", ".", "."],
        [".", ".", "#", ".", "."],
        ["#", "#", "#", "#", "#"],
        [".", ".", "#", ".", "."],
        [".", ".", "#", ".", "."],
    ]
    probs = validate_grid(grid)
    assert probs
    assert any("2 cells" in p for p in probs)


# --- build_puzzle_from_grid_map (primary path) -----------------------------


SMALL_MAP = """
WWWWW
W#W#W
WWWWW
W#W#W
WWWWW
"""


def test_build_puzzle_from_grid_map_writes_json(tmp_path: Path):
    grid = parse_grid_map(SMALL_MAP)
    clue_texts = [
        {"number": 1, "direction": "across", "text": "first row", "enumeration": [5]},
        {"number": 1, "direction": "down", "text": "first col", "enumeration": [5]},
    ]
    out_dir = tmp_path / "out"
    build_puzzle_from_grid_map(out_dir, grid, clue_texts, title="tiny")
    pj = json.loads((out_dir / "puzzle.json").read_text())
    assert pj["title"] == "tiny"
    assert pj["rows"] == 5 and pj["cols"] == 5
    by_id = {c["id"]: c for c in pj["clues"]}
    assert by_id["1A"]["text"] == "first row"
    assert by_id["1D"]["text"] == "first col"
    # Other clues exist with empty text
    assert any(c["text"] == "" for c in pj["clues"])


def test_build_puzzle_from_grid_map_rejects_nonexistent_clue(tmp_path: Path):
    grid = parse_grid_map(SMALL_MAP)
    clue_texts = [
        {"number": 99, "direction": "across", "text": "nope"},
    ]
    with pytest.raises(KeyError, match="99A"):
        build_puzzle_from_grid_map(tmp_path / "out", grid, clue_texts)


def test_build_puzzle_from_grid_map_rejects_invalid_grid(tmp_path: Path):
    grid = parse_grid_map("WW\nWW")  # 2-letter runs
    with pytest.raises(GridValidationError):
        build_puzzle_from_grid_map(tmp_path / "out", grid, [])


# --- reconstruct_from_clues (alternative path) ------------------------------


def test_reconstruct_from_clues_roundtrip_small():
    specs = [
        {"number": 1, "direction": "across", "length": 5, "row": 0, "col": 0},
        {"number": 1, "direction": "down", "length": 5, "row": 0, "col": 0},
        {"number": 2, "direction": "down", "length": 5, "row": 0, "col": 4},
        {"number": 3, "direction": "across", "length": 5, "row": 4, "col": 0},
    ]
    grid = reconstruct_from_clues(5, 5, specs)
    assert grid[0] == list(".....")
    assert grid[4] == list(".....")
    assert validate_grid(grid) == []


def test_reconstruct_from_clues_conflict_raises():
    specs = [
        {"number": 1, "direction": "across", "length": 3, "row": 0, "col": 0},
        {"number": 2, "direction": "down", "length": 3, "row": 0, "col": 3},
    ]
    with pytest.raises(GridValidationError):
        reconstruct_from_clues(3, 5, specs)


def test_build_puzzle_from_clues_attaches_text(tmp_path: Path):
    specs = [
        {"number": 1, "direction": "across", "length": 5, "row": 0, "col": 0,
         "text": "row one"},
        {"number": 1, "direction": "down", "length": 5, "row": 0, "col": 0},
        {"number": 2, "direction": "down", "length": 5, "row": 0, "col": 4},
        {"number": 3, "direction": "across", "length": 5, "row": 4, "col": 0},
    ]
    out_dir = tmp_path / "out"
    build_puzzle_from_clues(out_dir, 5, 5, specs, title="r")
    pj = json.loads((out_dir / "puzzle.json").read_text())
    by_id = {c["id"]: c for c in pj["clues"]}
    assert by_id["1A"]["text"] == "row one"


# --- set_clues_from_json ----------------------------------------------------


def test_set_clues_from_json_fills_text(tmp_path: Path):
    grid = parse_grid_map(SMALL_MAP)
    out_dir = tmp_path / "out"
    build_puzzle_from_grid_map(out_dir, grid, [], title="x")
    current = json.loads((out_dir / "puzzle.json").read_text())
    updates = {
        c["id"]: {"text": f"clue {c['id']}", "enumeration": [len(c["cells"])]}
        for c in current["clues"]
    }
    set_clues_from_json(out_dir, updates)
    refreshed = json.loads((out_dir / "puzzle.json").read_text())
    assert all(c["text"].startswith("clue ") for c in refreshed["clues"])

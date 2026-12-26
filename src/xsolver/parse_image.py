"""Crossword grid construction.

The image-parsing pipeline used to be OpenCV-based: detect the grid bbox,
threshold each cell, classify black vs white. That stage was the slowest and
most failure-prone step of every solve — perspective distortion in newspaper
photos broke the bbox detector, and once the bbox was off the per-cell
classifier silently produced nonsense grids.

We replaced it with a vision-model path: Claude reads the image directly,
emits a W/B grid map, and this module turns that map (plus a clue list) into
puzzle.json. Numbering, run lengths, and start positions are all derived from
the W/B layout, so the only thing the model has to get right is "is this cell
shaded or not."

Public API:
  - parse_grid_map(text)               — text -> 2D grid of "."/"#"
  - build_puzzle_from_grid_map(...)    — primary entry point
  - reconstruct_from_clues(...)        — alternative: build grid from clue
                                         start positions + lengths
  - build_puzzle_from_clues(...)       — wraps reconstruct_from_clues
  - validate_grid, number_cells, set_clues_from_json
"""

from __future__ import annotations

import json
from pathlib import Path

from xsolver.state import Puzzle, write_puzzle


def _build_clue_list(
    grid: list[list[str]],
    numbered: list[list[int | None]],
) -> list[dict]:
    """Build the minimal clue list (no text yet): id, number, direction, cells."""
    rows = len(grid)
    cols = len(grid[0]) if rows else 0
    idx_of: dict[tuple[int, int], int] = {}
    idx = 0
    for r in range(rows):
        for c in range(cols):
            if grid[r][c] == ".":
                idx_of[(r, c)] = idx
                idx += 1

    clues: list[dict] = []
    for r in range(rows):
        for c in range(cols):
            n = numbered[r][c]
            if n is None:
                continue
            if (c == 0 or grid[r][c - 1] == "#") and (
                c + 1 < cols and grid[r][c + 1] == "."
            ):
                cells = []
                cc = c
                while cc < cols and grid[r][cc] == ".":
                    cells.append(idx_of[(r, cc)])
                    cc += 1
                clues.append({
                    "id": f"{n}A",
                    "number": n,
                    "direction": "across",
                    "text": "",
                    "enumeration": [len(cells)],
                    "cells": cells,
                })
            if (r == 0 or grid[r - 1][c] == "#") and (
                r + 1 < rows and grid[r + 1][c] == "."
            ):
                cells = []
                rr = r
                while rr < rows and grid[rr][c] == ".":
                    cells.append(idx_of[(rr, c)])
                    rr += 1
                clues.append({
                    "id": f"{n}D",
                    "number": n,
                    "direction": "down",
                    "text": "",
                    "enumeration": [len(cells)],
                    "cells": cells,
                })
    return clues


def number_cells(grid: list[list[str]]) -> list[list[int | None]]:
    """Assign crossword numbering to white cells."""
    rows = len(grid)
    cols = len(grid[0]) if rows else 0
    numbered: list[list[int | None]] = [[None] * cols for _ in range(rows)]
    next_num = 1
    for r in range(rows):
        for c in range(cols):
            if grid[r][c] != ".":
                continue
            starts_across = (c == 0 or grid[r][c - 1] == "#") and (
                c + 1 < cols and grid[r][c + 1] == "."
            )
            starts_down = (r == 0 or grid[r - 1][c] == "#") and (
                r + 1 < rows and grid[r + 1][c] == "."
            )
            if starts_across or starts_down:
                numbered[r][c] = next_num
                next_num += 1
    return numbered


class GridValidationError(ValueError):
    """Raised when a grid fails structural sanity checks."""


def validate_grid(grid: list[list[str]], min_word_length: int = 3) -> list[str]:
    """Structural sanity-checks on a crossword grid.

    Returns a list of problem descriptions (empty = grid looks fine):

    - 180° rotational symmetry (standard British/American crossword convention).
    - No white run shorter than `min_word_length`.
    """
    rows = len(grid)
    cols = len(grid[0]) if rows else 0
    problems: list[str] = []

    asym = []
    for r in range(rows):
        for c in range(cols):
            if grid[r][c] != grid[rows - 1 - r][cols - 1 - c]:
                asym.append((r, c))
    if asym:
        problems.append(
            f"grid is not 180°-rotationally symmetric ({len(asym)} mismatched cells; "
            f"first at {asym[0]})"
        )

    for r in range(rows):
        c = 0
        while c < cols:
            if grid[r][c] == ".":
                start = c
                while c < cols and grid[r][c] == ".":
                    c += 1
                run = c - start
                if 1 < run < min_word_length:
                    problems.append(
                        f"across run at row {r} col {start} is {run} cells "
                        f"(< {min_word_length})"
                    )
            else:
                c += 1
    for c in range(cols):
        r = 0
        while r < rows:
            if grid[r][c] == ".":
                start = r
                while r < rows and grid[r][c] == ".":
                    r += 1
                run = r - start
                if 1 < run < min_word_length:
                    problems.append(
                        f"down run at col {c} row {start} is {run} cells "
                        f"(< {min_word_length})"
                    )
            else:
                r += 1

    return problems


_BLACK_CHARS = {"B", "#", "X", "1"}
_WHITE_CHARS = {"W", ".", "O", "0"}


def parse_grid_map(text: str) -> list[list[str]]:
    """Parse a multi-line W/B grid map into the internal 2D grid format.

    Accepted per-cell characters (case-insensitive):
      - white: W . O 0
      - black: B # X 1

    Blank lines and surrounding whitespace are ignored. Every non-blank line
    must have the same length (= number of columns).

    Raises ValueError on unrecognized characters or ragged rows.
    """
    rows: list[list[str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        row: list[str] = []
        for ch in line:
            up = ch.upper()
            if up in _BLACK_CHARS:
                row.append("#")
            elif up in _WHITE_CHARS:
                row.append(".")
            else:
                raise ValueError(
                    f"unrecognized cell character {ch!r} in grid map "
                    f"(expected one of W/B/./#)"
                )
        rows.append(row)
    if not rows:
        raise ValueError("empty grid map")
    width = len(rows[0])
    for i, r in enumerate(rows):
        if len(r) != width:
            raise ValueError(
                f"row {i} has {len(r)} cells but row 0 has {width} — grid is ragged"
            )
    return rows


def build_puzzle_from_grid_map(
    output_dir: Path,
    grid: list[list[str]],
    clue_texts: list[dict],
    title: str = "",
) -> None:
    """Build puzzle.json from a parsed W/B grid plus a clue text list.

    `grid` is the output of `parse_grid_map`. `clue_texts` is a list of
    `{"number": int, "direction": "across"|"down", "text": str,
      "enumeration": [int, ...]?}`. Lengths and start positions are derived
    from the grid; the caller does not need to supply them.

    Raises GridValidationError if the grid fails validate_grid().
    Raises KeyError if a clue is provided whose (number, direction) doesn't
    correspond to an actual clue start in the grid.
    """
    problems = validate_grid(grid)
    if problems:
        raise GridValidationError(
            "grid failed validation:\n  - " + "\n  - ".join(problems)
        )
    rows = len(grid)
    cols = len(grid[0])
    numbered = number_cells(grid)
    clues = _build_clue_list(grid, numbered)

    by_id = {c["id"]: c for c in clues}
    for spec in clue_texts:
        cid = f"{spec['number']}{'A' if spec['direction'] == 'across' else 'D'}"
        if cid not in by_id:
            raise KeyError(
                f"clue {cid} not present in grid — check the grid map or clue direction"
            )
        if "text" in spec:
            by_id[cid]["text"] = spec["text"]
        if "enumeration" in spec:
            by_id[cid]["enumeration"] = list(spec["enumeration"])

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    puzzle = Puzzle(title=title, rows=rows, cols=cols, grid=grid, clues=clues)
    write_puzzle(output_dir, puzzle)


def reconstruct_from_clues(
    rows: int,
    cols: int,
    clue_specs: list[dict],
) -> list[list[str]]:
    """Reconstruct a grid from per-clue start positions and lengths.

    `clue_specs` items: `{"number", "direction", "length", "row", "col"}`.
    Use this when you have positions but not a W/B map — `build_puzzle_from_grid_map`
    is usually easier.
    """
    grid: list[list[str]] = [["?"] * cols for _ in range(rows)]

    def mark(r: int, c: int, s: str) -> None:
        if not (0 <= r < rows and 0 <= c < cols):
            return
        if grid[r][c] == "?":
            grid[r][c] = s
        elif grid[r][c] != s:
            raise GridValidationError(
                f"clue conflict at ({r},{c}): already {grid[r][c]!r}, tried {s!r}"
            )

    for spec in clue_specs:
        n = int(spec["number"])
        d = spec["direction"]
        L = int(spec["length"])
        r = int(spec["row"])
        c = int(spec["col"])
        if d == "across":
            for k in range(L):
                mark(r, c + k, ".")
            mark(r, c - 1, "#")
            mark(r, c + L, "#")
        elif d == "down":
            for k in range(L):
                mark(r + k, c, ".")
            mark(r - 1, c, "#")
            mark(r + L, c, "#")
        else:
            raise ValueError(f"clue {n}: direction must be across/down, got {d}")

    for r in range(rows):
        for c in range(cols):
            mr, mc = rows - 1 - r, cols - 1 - c
            a, b = grid[r][c], grid[mr][mc]
            if a == b:
                continue
            if a == "?":
                grid[r][c] = b
            elif b == "?":
                grid[mr][mc] = a
            else:
                raise GridValidationError(
                    f"symmetry conflict: ({r},{c})={a!r} vs ({mr},{mc})={b!r}"
                )
    for r in range(rows):
        for c in range(cols):
            if grid[r][c] == "?":
                grid[r][c] = "#"

    problems = validate_grid(grid)
    if problems:
        raise GridValidationError(
            "reconstructed grid failed validation:\n  - " + "\n  - ".join(problems)
        )
    return grid


def build_puzzle_from_clues(
    output_dir: Path,
    rows: int,
    cols: int,
    clue_specs: list[dict],
    title: str = "",
) -> None:
    """Build puzzle.json from per-clue positions (alternative to the grid-map path)."""
    grid = reconstruct_from_clues(rows, cols, clue_specs)
    numbered = number_cells(grid)
    clues = _build_clue_list(grid, numbered)
    text_by_id = {
        f"{s['number']}{'A' if s['direction'] == 'across' else 'D'}": s
        for s in clue_specs
    }
    for c in clues:
        s = text_by_id.get(c["id"])
        if s is None:
            continue
        if "text" in s:
            c["text"] = s["text"]
        if "enumeration" in s:
            c["enumeration"] = list(s["enumeration"])
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    puzzle = Puzzle(title=title, rows=rows, cols=cols, grid=grid, clues=clues)
    write_puzzle(output_dir, puzzle)


def set_clues_from_json(output_dir: Path, updates: dict[str, dict]) -> None:
    """Apply a {clue_id: {text, enumeration}} override to puzzle.json."""
    pj_path = Path(output_dir) / "puzzle.json"
    data = json.loads(pj_path.read_text())
    by_id = {c["id"]: c for c in data["clues"]}
    for cid, upd in updates.items():
        if cid not in by_id:
            raise KeyError(f"clue id {cid} not in puzzle")
        if "text" in upd:
            by_id[cid]["text"] = upd["text"]
        if "enumeration" in upd:
            by_id[cid]["enumeration"] = list(upd["enumeration"])
    pj_path.write_text(json.dumps(data, indent=2))


if __name__ == "__main__":
    import sys

    from xsolver.cli import _parse_image_main

    raise SystemExit(_parse_image_main(sys.argv[1:]))

"""Print the tags, and the calibration board, at their true size."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .detect import cells, dictionary

PAPER_MM = {"a4": (210.0, 297.0), "a3": (297.0, 420.0), "letter": (215.9, 279.4)}
BOARD = {"squares": (7, 5), "square_mm": 35.0, "marker_mm": 26.0, "dict": cv2.aruco.DICT_5X5_100}


def _px(mm: float, dpi: int) -> int:
    return int(round(mm / 25.4 * dpi))


def _text(img, s, x, y, mm, dpi, thick=None):
    scale = _px(mm, dpi) / 22.0  # HERSHEY_SIMPLEX capitals are about 22 px high at scale 1
    cv2.putText(img, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, 0, thick or max(1, int(scale * 2)), cv2.LINE_AA)


def _ruler(img, x, y, dpi):
    """A 100 mm bar with a tick each 10 mm: measure it to check the print's scale."""
    for i in range(11):
        xi = x + _px(i * 10, dpi)
        cv2.line(img, (xi, y - _px(4 if i % 5 == 0 else 2.5, dpi)), (xi, y), 0, max(1, _px(0.25, dpi)))
    cv2.line(img, (x, y), (x + _px(100, dpi), y), 0, max(1, _px(0.25, dpi)))
    _text(img, "100 mm: measure this bar. Print at 100 %, no 'fit to page'.", x, y + _px(5.5, dpi), 2.6, dpi)


def tag_page(family: str, tag_id: int, size_m: float, paper: str = "a4", dpi: int = 300, note: str = "") -> np.ndarray:
    """One page: the tag, a white margin, the id under it, and a scale bar."""
    wmm, hmm = PAPER_MM[paper]
    n = cells(family)
    size_mm = size_m * 1000
    cell_mm = size_mm / n
    if size_mm + 2 * cell_mm > wmm - 10 or size_mm + 2 * cell_mm > hmm - 70:
        raise ValueError(f"a {size_mm:.0f} mm tag with its white margin does not fit on {paper}: make it smaller or use larger paper")
    W, H = _px(wmm, dpi), _px(hmm, dpi)
    page = np.full((H, W), 255, np.uint8)
    side = _px(size_mm, dpi)
    side -= side % n  # whole pixels per cell
    marker = cv2.aruco.generateImageMarker(dictionary(family), tag_id, side)
    x0, y0 = (W - side) // 2, _px(22, dpi) + _px(cell_mm, dpi)
    page[y0:y0 + side, x0:x0 + side] = marker
    # Marks at the middle of each side: the tag's centre is where their lines cross.
    c, t, m = side // 2, max(1, _px(0.25, dpi)), _px(cell_mm, dpi)
    for (ax, ay, bx, by) in ((x0 + c, y0 - m, x0 + c, y0 - m // 2), (x0 + c, y0 + side + m // 2, x0 + c, y0 + side + m),
                             (x0 - m, y0 + c, x0 - m // 2, y0 + c), (x0 + side + m // 2, y0 + c, x0 + side + m, y0 + c)):
        cv2.line(page, (ax, ay), (bx, by), 0, t)
    y = y0 + side + m + _px(20, dpi)
    _text(page, f"id {tag_id}", x0, y, 14, dpi)
    y += _px(10, dpi)
    _text(page, f"{family}   black square {side / dpi * 25.4:.1f} mm   this way up", x0, y, 3.5, dpi)
    if note:
        y += _px(8, dpi)
        _text(page, note[:70], x0, y, 3.5, dpi)
    _text(page, "medbot tag: keep the white margin, tape it flat, do not fold or laminate (glare).", x0, _px(12, dpi), 2.6, dpi)
    _ruler(page, x0, H - _px(16, dpi), dpi)
    return page


def charuco_board(square_m: float | None = None):
    sq = (square_m or BOARD["square_mm"] / 1000)
    return cv2.aruco.CharucoBoard(BOARD["squares"], sq, sq * BOARD["marker_mm"] / BOARD["square_mm"], cv2.aruco.getPredefinedDictionary(BOARD["dict"]))


def board_page(paper: str = "a4", dpi: int = 300) -> np.ndarray:
    """The ChArUco calibration board, 7 x 5 squares of 35 mm, on a page lying on its side."""
    hmm, wmm = PAPER_MM[paper]
    W, H = _px(wmm, dpi), _px(hmm, dpi)
    cols, rows = BOARD["squares"]
    sq = _px(BOARD["square_mm"], dpi)
    img = charuco_board().generateImage((cols * sq, rows * sq), marginSize=0)
    page = np.full((H, W), 255, np.uint8)
    x0, y0 = (W - cols * sq) // 2, _px(12, dpi)
    page[y0:y0 + rows * sq, x0:x0 + cols * sq] = img
    cv2.rectangle(page, (x0, y0), (x0 + cols * sq, y0 + rows * sq), 0, 1)
    _text(page, f"medbot calibration board: {cols} x {rows} squares of {sq / dpi * 25.4:.1f} mm. Glue it to something flat and stiff.", x0, y0 - _px(3, dpi), 2.6, dpi)
    _ruler(page, x0, H - _px(12, dpi), dpi)
    return page


def save_pages(pages: list[np.ndarray], path: str | Path, dpi: int = 300) -> list[Path]:
    """.pdf: one file, one page each, at true size. .png: one file per page."""
    from PIL import Image

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ims = [Image.fromarray(p) for p in pages]
    if path.suffix.lower() == ".pdf":
        ims[0].save(path, "PDF", resolution=float(dpi), save_all=True, append_images=ims[1:])
        return [path]
    out = []
    for i, im in enumerate(ims):
        p = path if len(ims) == 1 else path.with_name(f"{path.stem}-{i + 1}{path.suffix}")
        im.save(p, dpi=(dpi, dpi))
        out.append(p)
    return out

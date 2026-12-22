"""Spatial heuristics for a ball trajectory crossing the rim."""

from math import hypot

Point = tuple[int, int]
Observation = tuple[Point, int, int, int]


def clean_ball_pos(positions: list[Observation], frame: int, hoop: Observation | None = None) -> None:
    if len(positions) >= 2:
        (x1, y1), previous, width1, height1 = positions[-2]
        (x2, y2), current, width2, height2 = positions[-1]
        jumped = current - previous < 5 and hypot(x2 - x1, y2 - y1) > 4 * hypot(width1, height1)
        stretched = width2 * 2.0 < height2 or height2 * 2.0 < width2
        in_column = hoop is not None and in_hoop_column(positions[-1][0], hoop)
        if (jumped or stretched) and not in_column:
            positions.pop()
    while positions and frame - positions[0][1] > 45:
        positions.pop(0)


def clean_hoop_pos(positions: list[Observation]) -> None:
    if len(positions) >= 2:
        (x1, y1), previous, width1, height1 = positions[-2]
        (x2, y2), current, width2, height2 = positions[-1]
        jumped = current - previous < 5 and hypot(x2 - x1, y2 - y1) > 0.5 * hypot(width1, height1)
        stretched = width2 * 1.3 < height2 or height2 * 1.3 < width2
        if jumped or stretched:
            positions.pop()
    del positions[:-25]


def in_hoop_region(center: Point, hoop: Observation) -> bool:
    x, y = center
    (cx, cy), _, width, height = hoop
    return abs(x - cx) < width and cy - height < y < cy + 0.5 * height


def in_hoop_column(center: Point, hoop: Observation) -> bool:
    x, y = center
    (cx, cy), _, width, height = hoop
    return abs(x - cx) < width and cy - 2 * height < y < cy + 2.5 * height


def under_hoop(center: Point, hoop: Observation) -> bool:
    x, y = center
    (cx, cy), _, width, height = hoop
    return abs(x - cx) < width and cy + 0.5 * height < y < cy + 2.5 * height


def near_hoop_below(center: Point, hoop: Observation) -> bool:
    x, y = center
    (cx, cy), _, width, height = hoop
    return below_rim(center, hoop) and abs(x - cx) < 3 * width and y < cy + 3 * height


def above_rim(center: Point, hoop: Observation) -> bool:
    x, y = center
    (cx, cy), _, width, height = hoop
    return abs(x - cx) < 4 * width and cy - 2 * height < y < cy - 0.5 * height


def below_rim(center: Point, hoop: Observation) -> bool:
    return center[1] > hoop[0][1] + 0.5 * hoop[3]


def rim_crossing_x(positions: list[Observation], hoop: Observation) -> float | None:
    rim_y = hoop[0][1] - 0.5 * hoop[3]
    for above, below in reversed(list(zip(positions, positions[1:]))):
        if below[1] - above[1] > 4:
            continue
        (x1, y1), (x2, y2) = above[0], below[0]
        if y1 < rim_y <= y2:
            return x1 + (x2 - x1) * (rim_y - y1) / (y2 - y1)
    return None


def crosses_rim(positions: list[Observation], hoop: Observation) -> bool:
    crossing_x = rim_crossing_x(positions, hoop)
    if crossing_x is None:
        return False
    (cx, _), _, width, _ = hoop
    return abs(crossing_x - cx) < 0.4 * width + 10


def continuous_path(positions: list[Observation]) -> list[Observation]:
    if not positions:
        return []
    path = [positions[-1]]
    for point in reversed(positions[:-1]):
        later = path[0]
        if later[1] - point[1] > 4:
            break
        if hypot(later[0][0] - point[0][0], later[0][1] - point[0][1]) > max(80, 6 * hypot(point[2], point[3])):
            break
        path.insert(0, point)
    return path


def entered_rim(positions: list[Observation], hoop: Observation) -> bool:
    (cx, cy), _, width, height = hoop
    if crosses_rim(positions, hoop):
        return True
    return any(
        cy - height <= point[0][1] <= cy + height and abs(point[0][0] - cx) <= 0.65 * width
        for point in positions
    )


def made_shot(positions: list[Observation], hoop: Observation) -> bool:
    if not positions:
        return False
    crossing_x = rim_crossing_x(positions, hoop)
    if crossing_x is not None:
        # A continuous path that crosses the rim plane outside the opening is a miss,
        # even if the ball later falls under the hoop box.
        (cx, _), _, width, _ = hoop
        return abs(crossing_x - cx) < 0.4 * width + 10
    (cx, _), _, width, _ = hoop
    dropped_under = any(under_hoop(point[0], hoop) for point in positions)
    # A side miss can fall just inside the hoop box. Count the drop only after the ball entered the rim.
    if dropped_under and entered_rim(positions, hoop):
        return True
    approached = any(
        above_rim(point[0], hoop) and abs(point[0][0] - cx) <= 0.75 * width for point in positions
    )
    centered_drop = any(under_hoop(point[0], hoop) and abs(point[0][0] - cx) <= 0.55 * width for point in positions)
    return approached and centered_drop

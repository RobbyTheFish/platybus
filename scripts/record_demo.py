"""Record docs/assets/demo.gif: hub -> create-project wizard -> project -> SQL -> catalog.

Needs a running hub without a ``shop-analytics`` project and the built UI:

    cd web && npm ci && npm run build && cd ..
    uv run platybus hub init .tmp/demohub
    (cd .tmp/demohub && uv run platybus up -d --port 8830)
    uv run --no-project --with playwright --with pillow python scripts/record_demo.py
    (cd .tmp/demohub && uv run platybus down)

Playwright drives the installed Microsoft Edge (``--channel msedge``, the default) or
Chrome (``--channel chrome``); ``playwright install chromium`` and ``--channel chromium``
work too.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PROJECT_ID = "shop-analytics"
QUERY = [
    "select o.status, count(*) as orders,",
    "round(sum(p.amount), 2) as revenue",
    "from jaffle_shop.orders o",
    "join jaffle_shop.payments p on p.order_id = o.id",
    "group by all order by revenue desc",
]


class Recorder:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.frames: list[tuple[Image.Image, int]] = []

    def snap(self, hold: int = 120) -> None:
        img = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
        if self.frames and self.frames[-1][0].tobytes() == img.tobytes():
            last, previous = self.frames[-1]
            self.frames[-1] = (last, previous + hold)
        else:
            self.frames.append((img, hold))

    def type(self, text: str, step: int = 3, delay: int = 90) -> None:
        for i in range(0, len(text), step):
            self.page.keyboard.type(text[i : i + step])
            self.snap(delay)

    def save(self, out: Path, width: int) -> None:
        first = self.frames[0][0]
        height = round(first.height * width / first.width)
        images = [
            img.resize((width, height), Image.Resampling.LANCZOS).quantize(
                colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
            )
            for img, _ in self.frames
        ]
        images[0].save(
            out,
            save_all=True,
            append_images=images[1:],
            duration=[hold for _, hold in self.frames],
            loop=0,
            optimize=True,
            disposal=1,
        )


def record(base: str, rec: Recorder) -> None:
    page = rec.page
    page.goto(base + "/")
    page.wait_for_timeout(1200)
    rec.snap(1600)

    # Create a project: Demo pipeline template, DuckLake, dbt, Jaffle shop sample data.
    page.get_by_role("link", name="Create project").first.click()
    page.wait_for_timeout(600)
    rec.snap(500)
    page.get_by_label("Project name").click()
    rec.type("Shop analytics", step=2, delay=80)
    page.get_by_text("Demo pipeline", exact=True).click()
    page.wait_for_timeout(300)
    rec.snap(1200)
    for _ in range(2):  # Store, Transform
        page.get_by_role("button", name="Next").click()
        page.wait_for_timeout(500)
        rec.snap(1300)
    page.get_by_role("button", name="Next").click()  # Ingestion
    page.wait_for_timeout(500)
    rec.snap(700)
    page.get_by_label("Load a sample dataset into the primary store").select_option(
        label="Jaffle shop (~2.3k rows by default)"
    )
    page.wait_for_timeout(400)
    rec.snap(1200)
    page.get_by_role("button", name="Next").click()  # Review
    page.wait_for_timeout(500)
    rec.snap(1600)
    page.get_by_role("button", name="Create project").click()
    page.wait_for_timeout(300)
    rec.snap(1200)
    page.wait_for_url("**step=done**", timeout=120_000)
    page.wait_for_timeout(1500)
    rec.snap(2200)
    page.locator(f"main a[href='/p/{PROJECT_ID}']").first.click()
    page.wait_for_timeout(2000)
    rec.snap(2600)

    # SQL editor
    page.goto(f"{base}/p/{PROJECT_ID}/sql")
    page.wait_for_timeout(1500)
    rec.snap(600)
    page.locator(".monaco-editor").first.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    rec.snap(200)
    for n, line in enumerate(QUERY):
        rec.type(line, step=4, delay=60)
        page.keyboard.press("Escape")  # close autocomplete so Enter is a newline
        if n < len(QUERY) - 1:
            page.keyboard.press("Enter")
    rec.snap(700)
    page.get_by_role("button", name="Run query").click()
    page.wait_for_timeout(1500)
    rec.snap(3200)

    # Catalog
    page.goto(f"{base}/p/{PROJECT_ID}/catalog")
    page.wait_for_timeout(1500)
    rec.snap(1400)
    page.get_by_text("orders", exact=True).first.click()
    page.wait_for_timeout(1500)
    rec.snap(3000)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8830")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "assets" / "demo.gif")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--width", type=int, default=1000, help="GIF width in pixels")
    args = parser.parse_args(argv)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        rec = Recorder(page)
        try:
            record(args.base.rstrip("/"), rec)
        finally:
            browser.close()
    rec.save(args.out, args.width)
    size = args.out.stat().st_size / 1e6
    sys.stdout.write(f"{len(rec.frames)} frames, {size:.2f} MB -> {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

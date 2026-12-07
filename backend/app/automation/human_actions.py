import asyncio
import math
import random
from typing import List, Tuple, Optional
from playwright.async_api import Page

def bezier_curve(p0: Tuple[float, float], p1: Tuple[float, float], p2: Tuple[float, float], p3: Tuple[float, float], t: float) -> Tuple[float, float]:
    """Cubic Bézier formula."""
    cx = 3 * (p1[0] - p0[0])
    bx = 3 * (p2[0] - p1[0]) - cx
    ax = p3[0] - p0[0] - cx - bx

    cy = 3 * (p1[1] - p0[1])
    by = 3 * (p2[1] - p1[1]) - cy
    ay = p3[1] - p0[1] - cy - by

    t2 = t * t
    t3 = t2 * t

    x = (ax * t3) + (bx * t2) + (cx * t) + p0[0]
    y = (ay * t3) + (by * t2) + (cy * t) + p0[1]
    return (x, y)

async def human_mouse_move(page: Page, target_x: float, target_y: float, start_x: Optional[float] = None, start_y: Optional[float] = None, steps: int = 25):
    """
    Moves mouse smoothly along a Bézier curve with variable speed to simulate natural human hand movements.
    """
    if start_x is None or start_y is None:
        viewport = page.viewport_size or {"width": 1280, "height": 800}
        start_x = random.uniform(100, viewport["width"] - 100)
        start_y = random.uniform(100, viewport["height"] - 100)

    # Generate 2 intermediate control points with realistic jitter
    dx = target_x - start_x
    dy = target_y - start_y

    ctrl1_x = start_x + dx * random.uniform(0.2, 0.4) + random.uniform(-40, 40)
    ctrl1_y = start_y + dy * random.uniform(0.1, 0.3) + random.uniform(-40, 40)

    ctrl2_x = start_x + dx * random.uniform(0.6, 0.8) + random.uniform(-30, 30)
    ctrl2_y = start_y + dy * random.uniform(0.7, 0.9) + random.uniform(-30, 30)

    for i in range(1, steps + 1):
        t = i / steps
        cur_x, cur_y = bezier_curve(
            (start_x, start_y),
            (ctrl1_x, ctrl1_y),
            (ctrl2_x, ctrl2_y),
            (target_x, target_y),
            t
        )
        await page.mouse.move(cur_x, cur_y)
        # Variable delay: slower near start and end
        step_delay = random.uniform(0.005, 0.02)
        if i < 3 or i > steps - 3:
            step_delay *= 1.5
        await asyncio.sleep(step_delay)

async def human_type(page: Page, selector, text: str, delay_min_ms: int = 60, delay_max_ms: int = 180):
    """
    Types text into an element with variable human delays, supporting UTF-8 Vietnamese diacritics.
    Accepts either a CSS selector string or a Playwright Locator.
    """
    if isinstance(selector, str):
        await page.click(selector)
    else:
        await selector.click()
    await asyncio.sleep(random.uniform(0.2, 0.5))

    for char in text:
        await page.keyboard.type(char)
        # Random typing delay
        delay = random.uniform(delay_min_ms / 1000.0, delay_max_ms / 1000.0)
        if char in [" ", ",", "."]:
            # Cognitive hesitation on word boundaries
            delay += random.uniform(0.1, 0.35)
        await asyncio.sleep(delay)

async def human_scroll(page: Page, direction: str = "down", distance: int = 600, steps: int = 10):
    """
    Scrolls smoothly in increments rather than jumping to target scroll position.
    """
    sign = 1 if direction == "down" else -1
    delta_per_step = distance / steps
    for _ in range(steps):
        jitter = random.uniform(0.8, 1.2)
        step_dy = int(delta_per_step * jitter * sign)
        await page.mouse.wheel(0, step_dy)
        await asyncio.sleep(random.uniform(0.08, 0.18))

def random_watch_duration(min_sec: float = 4.0, max_sec: float = 30.0, mode: str = "lognormal") -> float:
    """
    Computes a realistic watch time using log-normal distribution to mimic real viewer retention curves.
    """
    # Mean of log(sec) ~ 2.3 (~10s), sigma ~ 0.6
    val = random.lognormvariate(2.3, 0.6)
    return max(min_sec, min(val, max_sec))

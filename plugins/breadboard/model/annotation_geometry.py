"""Layout of rotated text inside annotation boxes."""
import math
from .text_geometry import rotate_point


def textbox_layout(x, y, width, height, angle, padding=4):
    """Fit a rotated text layout inside an axis-aligned text box."""
    a = math.radians(angle)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    w, h = max(1, width-2*padding), max(1, height-2*padding)
    if s > c:
        w, h = h, w
    scale = min((width-2*padding)/max(1, w*c+h*s),
                (height-2*padding)/max(1, w*s+h*c))
    w, h = max(1, w*scale), max(1, h*scale)
    ox, oy = rotate_point(-w/2, -h/2, angle)
    return x+width/2+ox, y+height/2+oy, w, h

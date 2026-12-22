"""Small coordinate helpers using wx's counterclockwise angle convention."""
import math


def rotate_point(x, y, angle):
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    return x*c + y*s, -x*s + y*c

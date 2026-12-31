"""Classroom submission v1 for CSES 1643 (intentionally incorrect)."""
import sys


def solve(values):
    best = ending = 0
    for value in values:
        ending = max(0, ending + value)
        best = max(best, ending)
    return best


if __name__ == "__main__":
    n, *values = map(int, sys.stdin.buffer.read().split())
    if n < 1 or n != len(values):
        raise ValueError("Expected n >= 1 followed by n integers.")
    print(solve(values))

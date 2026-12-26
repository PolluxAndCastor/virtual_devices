def between(xs, ys, x):
    if x <= xs[0]:
        return ys[0]
    for (a, p), (b, q) in zip(zip(xs, ys), zip(xs[1:], ys[1:])):
        if x <= b:
            return p + (q - p) * (x - a) / (b - a)
    return ys[-1]

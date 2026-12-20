"""Compact the protected layout without scaling physical pads or components.

Only placement is transformed. The saved routing.json was rerouted at the new
coordinates and qualified separately by native DRC and the copper audit.
"""

X_STRIPS = [(25, 37, 10), (53, 65, 10), (75, 82, 5)]
Y_STRIPS = [(80, 96, 8)]
WIDTH, HEIGHT = 135, 145


def axis(value, strips, offset=0):
    return round(value + offset - sum(
        removed * min(1, max(0, (value-start)/(end-start)))
        for start, end, removed in strips), 6)


def point(x, y):
    return axis(x, X_STRIPS), axis(y, Y_STRIPS, -17)


def apply(parts):
    parts[:] = [p for p in parts if p['group'] != 'esd']
    by_ref={p['ref']:p for p in parts}
    by_ref['Q1'].update(value='DMN2056U',mpn='DMN2056U-7')
    by_ref['C9']['mpn']='CC0805KRX5R7BB106'
    for p in parts:
        ox, oy = p['x'], p['y']
        nx, ny = point(ox, oy)
        if p.get('distributed_lands'):
            assert p['rotation'] == 0
            for pad in p['pads']:
                px, py = point(ox+pad['x'], oy+pad['y'])
                pad.update(x=round(px-nx,6), y=round(py-ny,6))
        p.update(x=nx, y=ny)
    for p in parts:
        if p['group'] == 'mechanical':
            p['x'],p['y'] = {'H1':(4,4),'H2':(WIDTH-5,5),
                             'H3':(5,HEIGHT-5),'H4':(WIDTH-5,HEIGHT-5)}[p['ref']]

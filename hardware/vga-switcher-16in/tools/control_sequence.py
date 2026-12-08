"""GPIO-independent, break-before-make selection plan. Does not drive hardware."""

ENABLES=('EN_B1','EN_B2','EN_B3','EN_B4')
SELECTS=('S0','S1','S2','S3')


def selection(channel):
    if isinstance(channel,bool) or not isinstance(channel,int) or not 1<=channel<=16:
        raise ValueError('Channel must be an integer from 1 to 16')
    index=channel-1
    return dict(zip(SELECTS,[(index>>bit)&1 for bit in range(4)])),index//4


def plan(channel):
    """Apply writes in order; each wait is milliseconds, not video relock time.

    The caller must map signal names to unused 3.3 V GPIOs, request them with
    enables LOW, hold a single process lock over the entire sequence, and drive
    all enables LOW on exception/shutdown. Actual GPIO writes are deliberately
    not implemented here because host pin assignments have not been supplied.
    """
    bits,bank=selection(channel)
    return [dict(write={'EN_OUT':0}),
            dict(write={e:0 for e in ENABLES}),
            dict(wait_ms=1),dict(write=bits),dict(wait_ms=1),
            dict(write={ENABLES[bank]:1}),dict(wait_ms=1),
            dict(write={'EN_OUT':1})]


def disabled():
    return {**{e:0 for e in ENABLES},'EN_OUT':0}

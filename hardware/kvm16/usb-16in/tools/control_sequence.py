"""Pure combined VGA/USB sequence contract; no GPIO or configfs side effects.

The service executing this plan must hold one process lock, monitor host loss,
and execute fail_closed() on any error. It must confirm the gadget is self-powered.
"""
ENABLES=('EN_B1','EN_B2','EN_B3','EN_B4','EN_OUT','USB_REQUEST')
def fail_closed():return {key:0 for key in ENABLES}
def plan(channel,*,media_attached=False):
    if isinstance(channel,bool) or not isinstance(channel,int) or not 1<=channel<=16:
        raise ValueError('Channel must be an integer from 1 to 16')
    if media_attached:raise RuntimeError('Eject virtual media before changing server')
    index=channel-1
    return [
        {'action':'release_all_hid'},
        {'write':fail_closed()},
        {'action':'gadget_disconnect'},
        {'wait_ms':100},
        {'write':{f'S{i}':(index>>i)&1 for i in range(4)}},
        {'wait_ms':10},
        {'write':{f'EN_B{index//4+1}':1}},
        {'wait_ms':1},
        {'write':{'EN_OUT':1}},
        {'action':'require_selected_host_present'},
        {'action':'gadget_connect'},
        {'write':{'USB_REQUEST':1}},
        {'action':'await_enumeration_and_monitor_host_loss'},
    ]

def on_host_loss():
    return [{'write':{'USB_REQUEST':0}},{'action':'gadget_disconnect'}]

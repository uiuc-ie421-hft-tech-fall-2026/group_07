"""Safety-property checks over every old/new channel; does not emulate USB timing."""
from control_sequence import plan,fail_closed,on_host_loss
def main():
    for old in range(16):
        for new in range(1,17):
            state={**{f'S{i}':(old>>i)&1 for i in range(4)},**fail_closed()}
            state.update(USB_REQUEST=1,EN_OUT=1);state[f'EN_B{old//4+1}']=1
            disconnected=False;guard=0;present_checked=False
            for operation in plan(new):
                action=operation.get('action')
                if action=='gadget_disconnect':
                    assert state['USB_REQUEST']==0;disconnected=True
                if 'wait_ms' in operation and disconnected:guard+=operation['wait_ms']
                if action=='require_selected_host_present':present_checked=True
                if action=='gadget_connect':assert present_checked and guard>=100
                writes=operation.get('write',{})
                if any(k.startswith('S') and k[1:].isdigit() for k in writes):
                    assert disconnected and guard>=100 and all(state[k]==0 for k in fail_closed())
                if writes.get('USB_REQUEST'):
                    assert present_checked and sum(state[f'EN_B{i}'] for i in range(1,5))==1
                state.update(writes)
            assert sum(state[f'S{i}']<<i for i in range(4))==new-1
            assert state[f'EN_B{(new-1)//4+1}']==1 and state['USB_REQUEST']==1
    for channel in (0,17,True,1.5,'1'):
        try:plan(channel)
        except ValueError:pass
        else:raise AssertionError(channel)
    for channel in range(1,17):
        try:plan(channel,media_attached=True)
        except RuntimeError:pass
        else:raise AssertionError('Media allowed')
    assert on_host_loss()[0]['write']['USB_REQUEST']==0
    print('PASS: all 256 transitions disconnect before address changes; attached media blocked; host loss disconnects')
if __name__=='__main__':main()

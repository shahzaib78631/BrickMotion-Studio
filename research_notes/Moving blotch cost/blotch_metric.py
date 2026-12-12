import sys, numpy as np; from PIL import Image
from numpy.lib.stride_tricks import sliding_window_view as sw
R='/private/tmp/claude-501/s/512721033686/scratchpad/rec/'
L=lambda f:np.asarray(Image.open(R+f).convert('RGB')).astype(float).mean(-1)
def blur(a,k=6): return sw(np.pad(a,k,mode='edge'),(2*k+1,2*k+1)).mean((-1,-2))
for t in sys.argv[1:]:
    for ref,n in (('mv_ref.png',t+'_fast.png'),('slow_ref.png',t+'_slow.png')):
        a=L(n); d=a-L(ref); print('%-13s blotch %.2f fine %.2f mean %.1f/%.1f'%(n,np.abs(blur(d)).mean(), np.abs(d-blur(d)).mean(),a.mean(),L(ref).mean()))

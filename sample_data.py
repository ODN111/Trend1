from __future__ import annotations
import math, random, time
from models import Candle, Zone, Signal

def sample_candles(n=180, base=1.0850):
    random.seed(42); now=int(time.time()*1000); step=15*60*1000
    out=[]; p=base
    for i in range(n):
        drift=0.00007*math.sin(i/13)+0.000025
        if 90<i<104: drift-=0.00012
        if 104<=i<120: drift+=0.00022
        noise=random.gauss(0,0.00018)
        o=p; c=max(0.1,o+drift+noise)
        h=max(o,c)+abs(random.gauss(0,0.00012)); l=min(o,c)-abs(random.gauss(0,0.00012))
        out.append(Candle(now-(n-i)*step,o,h,l,c,random.randint(50,400)))
        p=c
    return out

def sample_signal(candles):
    i=len(candles)-45; e=len(candles)-31
    entry=candles[e].close; stop=entry-0.0011; target=entry+0.0024
    fvg=Zone(entry-0.00030,entry+0.00010,e-3,"BULLISH_FVG")
    ob=Zone(entry-0.00045,entry-0.00005,e-4,"BULLISH_OB")
    return Signal("LONG",i,e,entry,stop,target,(target-entry)/(entry-stop),90,entry-0.0010,entry-0.0012,fvg,ob,"Учебный пример: sweep -> CHoCH/BOS -> FVG/Order Block")

def old_money_sample_candles():
    now=int(time.time()*1000); step=15*60*1000
    out=[]
    for i in range(260):
        base=100+i*0.12
        if 235 <= i < 245:
            base-=(i-234)*0.35
        elif 245 <= i:
            base-=max(0,10-(i-245))*0.25
        o=base-0.05; c=base+0.05
        out.append(Candle(now-(260-i)*step,o,max(o,c)+0.2,min(o,c)-0.2,c,1000))
    return out


def grid_sample_candles():
    now=int(time.time()*1000); step=15*60*1000
    out=[]
    for i in range(120):
        base=100+0.5*((i%10)-5)/5
        if i==110: base=96.0
        elif i==111: base=95.5
        elif i==112: base=95.8
        o=base+0.1; c=base-0.1
        out.append(Candle(now-(120-i)*step,o,max(o,c)+0.2,min(o,c)-0.2,c,1000))
    return out

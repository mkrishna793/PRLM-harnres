"""Regenerate four Kaggle figures from the two public CSVs using matplotlib."""
import csv
from pathlib import Path
from collections import Counter
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle
from matplotlib.lines import Line2D

HERE = Path(__file__).resolve().parent
def read(name):
    with (HERE/name).open(encoding='utf-8') as f:
        return list(csv.DictReader(f))
runs = read("observations.csv")
coverage = read("coverage.csv")
assert [int(r['task']) for r in coverage] == list(range(1,30))
navy, ink, quiet = '#0C2239','#102F46','#435F72'
sea, mint, rust, ochre, grey = '#00746C','#73EAC8','#B94425','#905A00','#E3EAEF'
white, paper = '#FFFFFF','#F6F9FA'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':12,'text.color':ink})
def text(x,y,s,n=14,c=ink,bold=False,align='left',**kw):
    ax.text(x,y,s,ha=align,va='center',fontsize=n,color=c,weight='bold' if bold else 'normal',**kw)
def box(x,y,w,h,c,border=None,pad=.008):
    ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle=f'round,pad=0,rounding_size={pad}',
                                facecolor=c,edgecolor=border or c,lw=1.3))
def arrow(x,y,u,v,c=sea):
    ax.add_patch(FancyArrowPatch((x,y),(u,v),arrowstyle='-|>',mutation_scale=16,lw=1.8,color=c))
def canvas(bg=paper):
    global fig,ax
    fig=plt.figure(figsize=(14,8),facecolor=bg)
    ax=fig.add_axes([0,0,1,1]);ax.axis('off');ax.set(xlim=(0,1),ylim=(0,1))
def title(idx,label,headline,deck):
    canvas()
    text(.052,.937,'SMATER   /   PLE     •     '+idx+'    '+label,12,sea,True)
    text(.052,.86,headline,25,ink,True)
    text(.052,.798,deck,13,quiet)
def save(name):
    fig.savefig(HERE/(name+'.png'),dpi=150,facecolor=fig.get_facecolor())
    plt.close(fig)

def cover():
    canvas(navy)
    text(.064,.87,'PHYSICAL ENGINEERING’S LAST EXAM     /     SMATER RPLM',14,mint,True)
    text(.06,.665,'When the totals',42,white,True)
    text(.06,.56,'agree',42,white,True)
    text(.06,.40,'A test of recursive engineering programs',18,white)
    text(.06,.344,'against the files they actually delivered.',18,white)
    text(.064,.13,'DEVELOPMENT STUDY     •     RLB 3.2',12,mint,True)
    for y,lab,a,b in [(.61,'SOURCE',2,7),(.345,'OUTPUT',4,5)]:
        text(.665,y+.15,lab,12,mint,True)
        for i,v in enumerate([a,b]):
            box(.665+i*.087,y-.015,.072,.126,'#17465A')
            text(.701+i*.087,y+.048,str(v),25,white,True,'center')
        text(.843,y+.048,'=  9',23,mint,True)
    text(.666,.255,'Illustrative allocation',12,'#BBD0D8')
    save('cover')

def diagram():
    title('01','ARCHITECTURE','What the model proposes and what the kernel checks',
          'One selected model handles the root and child decisions. Each task has its own files, state and budget.')
    nodes=[
      ('01   Observe','Index files and tables.','Bind row, field and unit.'),
      ('02   Plan','Record rules and risks.','Review the source links.'),
      ('03   Program','Define typed operations.','Link inputs and outputs.'),
      ('06   Deliver','Read back the final bytes.','Seal or report a blocker.'),
      ('05   Challenge','Rebuild key quantities.','Check individual rows.'),
      ('04   Compare','Test rival assumptions.','Keep failed cases.')]
    for i,(label,line1,line2) in enumerate(nodes):
        x=.05+(i%3)*.313; y=.536 if i<3 else .222
        box(x,y,.274,.19,white,'#CADBE1')
        text(x+.017,y+.148,label,16,sea,True)
        text(x+.017,y+.092,line1,13)
        text(x+.017,y+.049,line2,13)
    for x in [.325,.638]:
        arrow(x,.628,x+.037,.628)
        arrow(x+.037,.316,x,.316)
    arrow(.814,.533,.814,.418)
    arrow(.501,.416,.501,.531,rust)
    text(.517,.475,'Revise a rule',11,rust,True)
    box(.05,.08,.9,.082,navy)
    text(.073,.121,'Stored per task',13,mint,True)
    text(.245,.121,'Source hashes   /   Working memory   /   Program revisions   /   Test results   /   Artifact hashes',12,white)
    save('architecture')

def cost():
    title('02','EFFICIENCY','More decisions did not guarantee a better result',
          'Each dot is a sealed attempt with a local score. Labels are task numbers. Filled dots use programmatic grading.')
    a=fig.add_axes([.112,.255,.83,.46],facecolor=white)
    a.set_xlim(21,116);a.set_ylim(-8,109);a.set_xticks([30,45,60,75,90,105]);a.set_yticks(range(0,101,20))
    a.tick_params(labelsize=11,colors=quiet,length=0,pad=9)
    a.set_xlabel('Recorded model decisions in the scored attempt',labelpad=9,color=ink)
    a.set_ylabel('Local points / 100',labelpad=10,color=ink)
    for s in a.spines.values():s.set_visible(False)
    a.grid(axis='y',color=grey)
    shift={('s',7):(-23,-1),('s',8):(9,-1),('s',3):(-21,-3),('s',2):(-23,0),
           ('s',9):(-18,0),('s',6):(-24,-7),('s',4):(1,-14),('a',4):(10,3),('a',2):(10,0),
           ('s',12):(-21,10),('a',1):(-21,8),('a',3):(9,6)}
    n=0
    for r in runs:
        if r['sealed']!='True' or r['points']=='':continue
        n+=1
        k='s' if 'sol' in r['model'] else 'a';c=sea if k=='s' else rust
        t=int(r['task']);x,y=int(r['decisions']),float(r['points'])
        a.scatter(x,y,s=102,edgecolors=c,facecolors=white if r['method']=='estimated' else c,linewidths=2,zorder=3)
        a.annotate(f'{t:02}',(x,y),xytext=shift.get((k,t),(9,2)),textcoords='offset points',
                   fontsize=10,weight='bold',color=c,va='center')
    assert n==15
    for x,c,txt in [(.112,sea,'Sol  /  V5.0–5.2   (11)'),(.37,rust,'Astra  /  V4.0   (4)'),(.60,ink,'Hollow dots are rubric estimates')]:
        ax.scatter(x,.105,s=77,facecolors=c if c!=ink else white,edgecolors=c,linewidths=2)
        text(x+.017,.105,txt,12,c,True)
    text(.099,.048,'Decision count is a compute proxy. It excludes earlier attempts and cannot establish token cost or a causal model effect.',11,quiet)
    save('score-vs-decisions')

def breakdown():
    title('03','COVERAGE','Where the evidence stops across 29 tasks',
          'One row per task. Findings describe selected experiments. An unsealed file remains open even if it was graded locally.')
    palette={'quantified':sea,'estimated':'#4456A3','ungraded':ochre,'open':rust,'outside':quiet}
    label={'quantified':'Checks','estimated':'Estimate','ungraded':'Ungraded','open':'Open','outside':'Outside study'}
    counts=Counter(r['status'] for r in coverage)
    for i,r in enumerate(coverage):
        x=.048+.465*(i//15);y=.722-(i%15)*.038
        state=r['status']; shade=palette[state]
        if i%15%2==0:box(x,y-.017,.437,.034,white,pad=.002)
        text(x+.008,y,r['task'].zfill(2),10,shade,True)
        text(x+.036,y,r['short_name'],10.5,ink,True)
        text(x+.19,y,label[state],10,shade,True)
        desc=r['finding'] if state!='outside' else '—'
        text(x+.273,y,desc,10,quiet)
    text(.056,.11,'     /     '.join(f'{counts[s]} {label[s].lower()}' + ('s' if s=='estimated' else '') for s in palette),14,ink,True)
    text(.056,.059,'Checks and estimates refer to local scoring. No row implies a Kaggle grade. Tasks 18–29 fall outside these campaigns.',11,quiet)
    save('coverage')

if __name__=='__main__':
    cover(); diagram(); cost(); breakdown()

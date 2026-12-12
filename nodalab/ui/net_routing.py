"""Resolve physical islands before and after native routing on active-cell labels."""
from math import floor,ceil
from PyQt6.QtCore import QPointF
from nodalab.engine.native_eda_jobs import mask_job

METALS = (8,10,30,50,67)
VIAS = {19:(8,10),29:(10,30),49:(30,50),66:(50,67)}


def islands(library, top):
    from .silicon import geometry
    pins = [(s['label'],s['xy'][0],s['layer'][0]) for s in library[top]['shapes']
            if 'label' in s and s['layer'][1]==25 and s['layer'][0] in METALS]
    shapes = [(m,path) for (m,d),path in geometry(library,top)
              if d==0 and (m in METALS or m in VIAS)]
    if len(shapes)>3000 or len(pins)>256:
        raise ValueError('Cell routing limit: 3000 conductors / 256 terminals')
    parent = list(range(len(shapes)))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i
    boxes = [p.boundingRect() for _,p in shapes]
    active = []
    for i in sorted(parent,key=lambda j:boxes[j].left()):
        m,p = shapes[i]
        active = [j for j in active if boxes[j].right()>=boxes[i].left()]
        for j in active:
            n,q = shapes[j]
            if (m==n or m in VIAS.get(n,()) or n in VIAS.get(m,())) and p.intersects(q):
                parent[root(i)]=root(j)
        active.append(i)
    owners = {}
    nets = {}
    for name,xy,metal in pins:
        node = next((root(i) for i,(m,p) in enumerate(shapes)
                     if m==metal and p.contains(QPointF(*xy))),None)
        if node is None:
            raise ValueError(f'{name}: missing Metal{METALS.index(metal)+1} at {xy}')
        if node in owners:
            if owners[node]!=name:
                raise ValueError(f'{owners[node]} ↔ {name}: short')
            continue
        owners[node]=name
        nets.setdefault(name,[]).append([*xy,metal])
    blocks = [dict(layer=shapes[i][0],net=owners.get(root(i)),
                   rect=[floor(b.left()),floor(b.top()),ceil(b.right()),ceil(b.bottom())])
              for i,b in enumerate(boxes)]
    return {k:v for k,v in nets.items() if len(v)>1},blocks


def route_all(library, top, width):
    nets,blocks = islands(library,top)
    if not nets:
        return None
    result = mask_job('nets',nets=nets,blocks=blocks,width=width)
    candidate = dict(library)
    candidate[top] = dict(shapes=library[top]['shapes']+result['shapes'])
    missing,_ = islands(candidate,top)
    if missing:
        raise ValueError('Open nets: '+', '.join(missing))
    return result


def route_hierarchy(library, top, width):
    """Stage all edits. Parent pins are explicit, scoped to the parent cell."""
    graph = {name: [s['ref'] for s in cell['shapes'] if 'ref' in s]
             for name, cell in library.items()}
    order = mask_job('hierarchy', top=top, cells=graph)['order']
    candidate = dict(library)
    changes = {}
    for name in order:
        shapes = library[name]['shapes']
        if not any('label' in s and s['layer'][1] == 25 for s in shapes):
            continue
        result = route_all(candidate, name, width)
        if result:
            changes[name] = result
            candidate[name] = dict(shapes=shapes + result['shapes'])
    return changes

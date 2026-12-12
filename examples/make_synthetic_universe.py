"""Generate reproducible demonstration data; observations are not market data."""
import argparse
import csv
import random
from pathlib import Path
from statarb.data import synthetic


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',default='synthetic-universe.csv')
    parser.add_argument('--metadata-output',help='also write synthetic per-symbol metadata')
    parser.add_argument('--opens-output',help='also write synthetic opens equal to prior closes')
    args=parser.parse_args()
    paths=[Path(p).resolve() for p in (args.output,args.metadata_output,args.opens_output) if p]
    if len(paths)!=len(set(paths)):
        parser.error('output paths must be different')
    rng=random.Random(7)
    z=80.0
    with open(args.output,'w',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['date','X','Y','Z'])
        for b in synthetic():
            z=max(1,z+rng.gauss(0,0.8))
            writer.writerow([b.date,b.x,b.y,z])
    if args.metadata_output:
        with open(args.output,newline='') as source, open(args.metadata_output,'w',newline='') as target:
            reader=csv.DictReader(source)
            writer=csv.writer(target)
            writer.writerow(['date','symbol','eligible','shortable','lot','dividend','split'])
            for row in reader:
                for symbol in ('X','Y','Z'):
                    writer.writerow([row['date'],symbol,1,1,1,0,1])
    if args.opens_output:
        with open(args.output,newline='') as source, open(args.opens_output,'w',newline='') as target:
            reader=csv.DictReader(source)
            writer=csv.DictWriter(target,fieldnames=['date','X','Y','Z'])
            writer.writeheader()
            previous=None
            for row in reader:
                opening=previous if previous is not None else row
                writer.writerow({'date':row['date'],**{symbol:opening[symbol] for symbol in ('X','Y','Z')}})
                previous=row
    print('Wrote synthetic universe to',args.output)

if __name__=='__main__': main()

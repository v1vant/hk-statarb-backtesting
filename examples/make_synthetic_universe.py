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
    args=parser.parse_args()
    if args.metadata_output and Path(args.metadata_output).resolve()==Path(args.output).resolve():
        parser.error('output and metadata-output must be different')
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
    print('Wrote synthetic universe to',args.output)

if __name__=='__main__': main()

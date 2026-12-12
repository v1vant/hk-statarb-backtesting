"""Generate reproducible demonstration data; observations are not market data."""
import argparse
import csv
import random
from statarb.data import synthetic


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',default='synthetic-universe.csv')
    args=parser.parse_args()
    rng=random.Random(7)
    z=80.0
    with open(args.output,'w',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['date','X','Y','Z'])
        for b in synthetic():
            z=max(1,z+rng.gauss(0,0.8))
            writer.writerow([b.date,b.x,b.y,z])
    print('Wrote synthetic universe to',args.output)

if __name__=='__main__': main()

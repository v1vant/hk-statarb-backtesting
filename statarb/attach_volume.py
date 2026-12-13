"""Join complete wide share volumes into existing dated universe metadata."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
from .bootstrap import file_hash
from .liquidity import read_symbol_volumes
from .metadata import read_metadata
from .screen import read_universe


def attach(prices_path, metadata_path, volumes_path):
    """Validate identical grids and return metadata rows with explicit volumes."""
    names,observations=read_universe(prices_path,allow_missing=True)
    read_metadata(metadata_path,names,observations)
    dates,volumes=read_symbol_volumes(volumes_path)
    if [day.isoformat() for day in dates]!=[day for day,_ in observations]:
        raise ValueError('volume dates must exactly match price dates')
    if set(volumes[0])!=set(names): raise ValueError('volume symbols must exactly match price symbols')
    by_date={day.isoformat():values for day,values in zip(dates,volumes)}
    for day,_ in observations:
        for name in names:
            if by_date[day][name] is None:
                raise ValueError(f'missing volume for {name} on {day}; no values are filled')
    with open(metadata_path,newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f); columns=reader.fieldnames or []
        if 'volume' in columns: raise ValueError('metadata already contains volume; use a source without that column')
        records=[]
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError('metadata row has the wrong number of fields')
            row['volume']=by_date[row['date']][row['symbol']]
            records.append(row)
    return names,observations,columns+['volume'],records


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prices',required=True,help='wide date,symbol close CSV')
    p.add_argument('--metadata',required=True,help='complete long-form metadata without volume')
    p.add_argument('--volumes',required=True,help='wide date,symbol share volume CSV')
    p.add_argument('--output',required=True,help='new long-form metadata CSV with volume')
    p.add_argument('--report',help='optional provenance JSON')
    args=p.parse_args()
    try:
        inputs=[Path(path).resolve() for path in (args.prices,args.metadata,args.volumes)]
        outputs=[Path(path).resolve() for path in (args.output,args.report) if path]
        if len(outputs)!=len(set(outputs)) or any(path in inputs for path in outputs):
            raise ValueError('outputs must be distinct from one another and all inputs')
        names,observations,columns,records=attach(args.prices,args.metadata,args.volumes)
        report={'symbols':names,'start':observations[0][0],'end':observations[-1][0],
                'dates':len(observations),'metadata_rows':len(records),
                'prices_sha256':file_hash(args.prices),'metadata_sha256':file_hash(args.metadata),
                'volumes_sha256':file_hash(args.volumes),'output':str(Path(args.output).resolve())}
        with open(args.output,'w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=columns); writer.writeheader(); writer.writerows(records)
        report['output_sha256']=file_hash(args.output)
        encoded=json.dumps(report,indent=2,allow_nan=False)
        if args.report:
            with open(args.report,'w',encoding='utf-8') as f: f.write(encoded+'\n')
    except (OSError,ValueError,TypeError,KeyError) as exc:
        p.error(str(exc))
    print(encoded)


if __name__=='__main__': main()

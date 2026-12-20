"""Package the current separate component iterations; exclude downloaded references."""
from pathlib import Path
import zipfile
R=Path(__file__).resolve().parent
archive=R.parent/'X10DRU-drive-C2-rear-R1.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for module in ['drive-module','rear-module']:
        for p in sorted((R/module).rglob('*')):
            if not p.is_file() or '__pycache__' in p.parts or p.name=='.gitignore':continue
            if 'reference' in p.parts and p.name!='manifest.json':continue
            z.write(p,p.relative_to(R))
    z.write(Path(__file__),'package_modules.py')
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    names=set(z.namelist())
    for expected in ['rear-module/cut/R1_rear_lower_FIT_PATTERN.dxf','rear-module/rear_dimensions.json','drive-module/cad/drive_module.scad']:
        assert expected in names
    print(f'{archive}: {len(names)} files, {archive.stat().st_size} bytes; integrity verified')

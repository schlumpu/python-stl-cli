import os
from pathlib import Path
import sys
import shutil
import tempfile

from alive_progress import alive_bar

from process import decimate, clean, repair
from solidify import make_solid
from convert import CONVERTERS, stl_path
from supports import remove_supports
from logger import logger, configure_logging
from args import args

configure_logging(args.verbose)

if args.verbose:
    logger.info('arguments', args=vars(args))


def find_inputs(root):
    extensions = {".stl", *CONVERTERS}
    found = [p for p in root.rglob("*")
             if p.suffix.lower() in extensions and p.is_file()]
    # STL files first, so they win over files that would convert to the same name
    found.sort(key=lambda p: (p.suffix.lower() != ".stl", str(p)))

    paths, claimed = [], set()
    for path in found:
        if path.suffix.lower() == ".stl":
            target = path.with_suffix("")
        else:
            target = stl_path(path).with_suffix("")
        if path.suffix.lower() in CONVERTERS and target in claimed:
            logger.warning("skip_duplicate_output", path=str(path))
            continue
        claimed.add(target)
        paths.append(path)
    return paths


input_root = Path(f'{args.input}')
pathlist = find_inputs(input_root)

columns = shutil.get_terminal_size().columns/2
with alive_bar(len(pathlist), enrich_print=False, length=columns, spinner=None, dual_line=True) as bar:
    for inputpath in pathlist:
        tmp = None
        sourcepath = inputpath
        converter = CONVERTERS.get(sourcepath.suffix.lower())
        try:
            if args.input == '.':
                outputpath = Path.joinpath(Path(args.output), inputpath)
            else:
                outputpath = Path(str(inputpath).replace(args.input, args.output, 1))
            if converter:
                outputpath = outputpath.with_name(stl_path(sourcepath).name)

            needs_confirm = inputpath == outputpath or (
                converter and outputpath.exists()
            )
            if needs_confirm and not args.overwrite:
                sys.stdout.write(f'confirm overwrite {outputpath} [y/N]')
                choice = input().lower()
                if choice != 'y':
                    continue

            bar.text(f'{sourcepath}')

            Path(outputpath.parents[0]).mkdir(parents=True, exist_ok=True)
            if converter:
                tmp = tempfile.TemporaryDirectory()
                converted = Path(tmp.name) / f'{sourcepath.stem}.stl'
                if not converter(sourcepath, converted, verbose=args.verbose):
                    continue
                inputpath = converted

            if args.remove_supports:
                if tmp is None:
                    tmp = tempfile.TemporaryDirectory()
                stripped = Path(tmp.name) / 'unsupported.stl'
                if not remove_supports(inputpath, stripped, verbose=args.verbose):
                    continue
                inputpath = stripped

            if args.max_file_size:
                size_mb = os.path.getsize(inputpath) / (1024 * 1024)
                if args.max_file_size < size_mb:
                    args.decimate = 1 - (args.max_file_size / size_mb)
                else:
                    args.decimate = 0
            if args.decimate is not None:
                decimate(
                    inputpath, 
                    outputpath, 
                    decimate_factor=args.decimate, 
                    verbose=args.verbose
                )
            if args.clean:
                clean(outputpath, verbose=args.verbose)

            if args.repair:
                repair(inputpath, outputpath, verbose=args.verbose)

            if args.make_solid:
                make_solid(
                    inputpath,
                    outputpath,
                    verbose=args.verbose
                )
        finally:
            if tmp is not None:
                tmp.cleanup()
            bar()   # update progress bar

import os
from pathlib import Path
import sys
import shutil
import tempfile

from alive_progress import alive_bar

from process import decimate, clean, repair
from solidify import make_solid
from convert import CONVERTERS, output_names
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
        targets = [
            (path.parent / name).with_suffix("")
            for name in output_names(path)
        ]
        if path.suffix.lower() in CONVERTERS and any(target in claimed for target in targets):
            logger.warning("skip_duplicate_output", path=str(path))
            continue
        claimed.update(targets)
        paths.append(path)
    return paths


def mapped_output(sourcepath, name):
    if args.input == '.':
        mapped = Path.joinpath(Path(args.output), sourcepath)
    else:
        mapped = Path(str(sourcepath).replace(args.input, args.output, 1))
    return mapped.with_name(name)


def process_model(inputpath, outputpath, tmp):
    Path(outputpath.parents[0]).mkdir(parents=True, exist_ok=True)
    if args.remove_supports:
        stripped = Path(tmp.name) / f'{outputpath.stem}_unsupported.stl'
        if not remove_supports(inputpath, stripped, verbose=args.verbose):
            return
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


input_root = Path(f'{args.input}')
pathlist = find_inputs(input_root)

columns = shutil.get_terminal_size().columns/2
with alive_bar(len(pathlist), enrich_print=False, length=columns, spinner=None, dual_line=True) as bar:
    for inputpath in pathlist:
        tmp = None
        sourcepath = inputpath
        converter = CONVERTERS.get(sourcepath.suffix.lower())
        try:
            names = output_names(sourcepath)
            outputpaths = [mapped_output(sourcepath, name) for name in names]

            existing = [path for path in outputpaths if path.exists()]
            needs_confirm = (not converter and sourcepath == outputpaths[0]) or (
                converter and existing
            )
            if needs_confirm and not args.overwrite:
                listed = ', '.join(str(path) for path in (existing or outputpaths))
                sys.stdout.write(f'confirm overwrite {listed} [y/N]')
                choice = input().lower()
                if choice != 'y':
                    continue

            bar.text(f'{sourcepath}')

            if converter:
                tmp = tempfile.TemporaryDirectory()
                if sourcepath.suffix.lower() == '.lys':
                    converted = converter(sourcepath, tmp.name, verbose=args.verbose)
                else:
                    dest = Path(tmp.name) / names[0]
                    converted = converter(sourcepath, dest, verbose=args.verbose)
                if not converted:
                    continue
                for meshpath, outputpath in zip(converted, outputpaths):
                    process_model(meshpath, outputpath, tmp)
            else:
                if args.remove_supports and tmp is None:
                    tmp = tempfile.TemporaryDirectory()
                process_model(sourcepath, outputpaths[0], tmp)
        finally:
            if tmp is not None:
                tmp.cleanup()
            bar()   # update progress bar

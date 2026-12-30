
# Install
```bash
$git clone <repository>
$cd <repository>
$python3 -m venv venv
$pip install -r requirements.txt
```

Optional: install a `stl-cli` command on your PATH. Set `ROOT` to the clone directory (after `cd <repository>`, that is the current directory):

```bash
ROOT="$(pwd)"
mkdir -p ~/.local/bin
cat > ~/.local/bin/stl-cli <<EOF
#!/bin/sh
exec "$ROOT/venv/bin/python" "$ROOT/src/stl-cli" "\$@"
EOF
chmod +x ~/.local/bin/stl-cli
```

`~/.local/bin` must be on `PATH`. After that, run `stl-cli` from any directory.

Optional: enable bash tab completion for `stl-cli` flags. bash-completion must be enabled in the shell (Ubuntu's default `~/.bashrc` already loads it):

```bash
mkdir -p ~/.local/share/bash-completion/completions
cp completions/stl-cli ~/.local/share/bash-completion/completions/stl-cli
```

Open a new terminal, or source that file, then `stl-cli --re<Tab>` completes to `--remove-supports`. `-i` and `-o` complete directory names.

# Run
```bash
$python src/stl-cli/ -h
usage: stl-cli [-h] [-i INPUT] [-o OUTPUT] [-d DECIMATE] [-v] [-c] [-y] [-r]
               [--remove-supports] [-s] [-m MAX_FILE_SIZE]

Convert 3MF, AGS and LYS files to STL, then decimate and remove metadata

options:
  -h, --help            show this help message and exit
  -i INPUT, --input INPUT
                        input folder; if ommitted, current directory
  -o OUTPUT, --output OUTPUT
                        output folder; if same as input, will overwrite files;
                        if ommitted, will use input folder
  -d DECIMATE, --decimate DECIMATE
                        decimate factor, from 0 to 1, 0 means no decimation
  -v, --verbose         display verbose logs
  -c, --clean           remove metadata
  -y, --overwrite       confirm inplace processing; if not set, will prompt
                        for confirmation
  -r, --repair          repair (remove supports, experimental)
  --remove-supports     keep only the largest connected shell and drop it to
                        z=0
  -s, --make-solid      make solid (MeshMixer-style); value is voxel size, 0
                        disables stage
  -m MAX_FILE_SIZE, --max-file-size MAX_FILE_SIZE
                        attempt to reduce file size to provided value (in MB);
                        will overwrite decimate value

```

### Examples
```bash
$python src/stl-cli/ -y -d 0.75 -i input/ -o output/
    # will reduce models in input/ folder by 75% and save them to output/ folder
$python src/stl-cli/ -y -d 0.5 -i input/
    # will reduce models in input/ folder by 50% and overwrite them
$python src/stl-cli/ -y -c -i input/ -o output/
    # will clean (remove stl metadata) models in input/ folder and save them to output/ folder
$python src/stl-cli/ -y -i input/ -o output/
    # will convert any .3mf, .ags and .lys files to .stl, then process the meshes
    # "X (Supported).ags" is written as "X.stl", without the supports
    # "X.lys" is written as "X.stl", or "X_1.stl", "X_2.stl", ... when the file holds several models
$python src/stl-cli/ -y --remove-supports -i input/ -o output/
    # keeps only the largest connected shell (the model) and drops it to z=0
    # use -o so the original supported files are left in place
```

`.lys` conversion extracts the stored model meshes and leaves the supports behind. Scale, rotation, position, and probably hollowing or holes set in Lychee are not applied, because that scene data cannot be read. Meshes come out as stored, centred on the origin. Copies of a model on a plate may come out only once. Supports that were already part of an imported STL stay in the mesh; `--remove-supports` may help.

# Convert .obj to .stl
Will convert to text stl; python-stl-cli with a -d factor of 0 can be used to convert to binary stl.
```bash
    # install assimp
    sudo apt update
    sudo apt install -y assimp-utils libassimp5

    # apply to all .stl files in subfolder
    find ./ -type f -name "*.obj" -exec assimp export "{}" "{}".stl \;
```

# TODO:
    [ ] add tests
    [ ] [https://pymeshfix.pyvista.org/](https://pymeshfix.pyvista.org/)

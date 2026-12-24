# inside PATH FOLDER: true if PATH is FOLDER or anywhere below it, through links and shared mounts too. PATH need not exist.
inside() {
  local path=$1
  [[ ${path%/}/ != "${2%/}"/* ]] || return 0
  while [[ ! -e $path ]]; do path=$(dirname "$path"); done
  [[ -d $path ]] || path=$(dirname "$path")
  path=$(cd "$path" && pwd -P)
  while [[ ! $path -ef $2 ]]; do
    [[ $path != / ]] || return 1
    path=$(dirname "$path")
  done
}

# keys_apart KEYS_DIR FOLDER...: stop if the keys share a place with any of these folders.
keys_apart() {
  local keys=$1 folder
  shift
  for folder in "$@"; do
    if inside "$keys" "$folder" || inside "$folder" "$keys"; then
      echo "Keep the keys outside $folder. Inside the build container, ~ is a folder in WORK_DIR, so give the full path" >&2
      exit 1
    fi
  done
}

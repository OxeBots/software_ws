#!/bin/bash

# Set the default build type (Debug, Release, RelWithDebInfo and MinSizeRel)
BUILD_TYPE=RelWithDebInfo
# Padrão: 2 pacotes simultâneos e no máximo 2 jobs por pacote
PARALLEL_WORKERS=2
JOBS=2
NICE_CMD=()
COLCON_ARGS=()

# --slow é tratada aqui; as demais opções são repassadas ao colcon
for arg in "$@"; do
    if [ "$arg" == "--slow" ]; then
        echo "Modo lento ativado: 1 pacote por vez, em baixa prioridade"
        PARALLEL_WORKERS=1
        NICE_CMD=(nice -n 19)
    else
        COLCON_ARGS+=("$arg")
    fi
done

# MAKEFLAGS evita que o colcon injete -j16 automaticamente no cmake --build
export CMAKE_BUILD_PARALLEL_LEVEL=${JOBS}
export MAKEFLAGS="-j${JOBS}"

"${NICE_CMD[@]}" colcon build \
    --symlink-install \
    --parallel-workers ${PARALLEL_WORKERS} \
    --cmake-args "-DCMAKE_BUILD_TYPE=${BUILD_TYPE}" "-DCMAKE_EXPORT_COMPILE_COMMANDS=On" \
    "${COLCON_ARGS[@]}"

BUILD_RESULT=$?

if [ $BUILD_RESULT -eq 0 ]; then
    python3 -c "import json, glob; out=[]; [out.extend(json.load(open(f))) for f in glob.glob('build/*/compile_commands.json')]; json.dump(out, open('compile_commands.json', 'w'), indent=2)"
else
    echo "Build falhou"
fi

source install/setup.bash

exit $BUILD_RESULT

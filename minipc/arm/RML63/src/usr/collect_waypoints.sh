#!/usr/bin/env bash
# Interactive teaching of measured RML63 arm poses.
set -e

usage() {
    cat <<'HELP'
用法：bash collect_waypoints.sh [all|grasp|place|grasp1|grasp2]
  all    采集 Home、抓取点 1、三个共用放置点，最后采集抓取点 2（默认）
  grasp  采集 Home、抓取点 1、抓取点 2
  grasp1 只采集抓取点 1
  grasp2 只采集抓取点 2
  place  仅采集 Preplace、Place、Retreat

已记录的点按回车保留，输入 r 重新采集。新点停稳后按回车采集。
输入 s 跳过当前点，q 退出。每个采集成功的点都会立即保存。
HELP
}

if (( $# > 1 )); then usage >&2; exit 2; fi
case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    all|grasp|place|grasp1|grasp2) sequence=$1 ;;
    '')
        echo '选择采集范围：[1] 抓取和放置（默认）  [2] 两个抓取点  [3] 仅放置  [4] 仅抓取点 1  [5] 仅抓取点 2'
        read -r -p '输入编号，按回车继续，q 退出：' choice || exit 0
        case "$choice" in
            1|'') sequence=all ;;
            2) sequence=grasp ;;
            3) sequence=place ;;
            4) sequence=grasp1 ;;
            5) sequence=grasp2 ;;
            q) exit 0 ;;
            *) usage >&2; exit 2 ;;
        esac ;;
    *) usage >&2; exit 2 ;;
esac

usr_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
workspace="$(cd -- "$usr_dir/../.." && pwd)"
set --
export PYTHONNOUSERSITE=1
source /opt/ros/noetic/setup.bash
source "$workspace/devel/setup.bash"

# Hold the lock across prompts so two collection sessions cannot overwrite each other.
exec 9<"$usr_dir/fixed_grasp/config"
if ! flock -n 9; then
    echo '已有采集脚本运行，请在原终端继续。' >&2
    exit 1
fi

if [[ "$sequence" != place ]]; then
    echo '抓取时让两指对准实际夹持面。保存 Grasp 后会自动生成正上方 15 cm 的 Pregrasp 和 Lift。'
fi
if [[ "$sequence" == all || "$sequence" == place ]]; then
    echo '放置时保持三个点的夹爪朝向一致。Place 选在物体已被承托、可以松爪的位置。'
fi
exec /usr/bin/python3 "$usr_dir/fixed_grasp/scripts/teach.py" --sequence "$sequence"

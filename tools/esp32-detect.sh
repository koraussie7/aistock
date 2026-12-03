#!/usr/bin/env bash
# ESP32 보드 감지 도구
# 칩 / 플래시 / PSRAM / 파티션 정보를 읽어 xiaozhi 호환성을 판정한다.
# 사용: ./esp32-detect.sh [포트]

set -uo pipefail

IDF_HELPER="$HOME/.espressif_idf_env"
[ -f "$IDF_HELPER" ] && . "$IDF_HELPER" >/dev/null 2>&1

if ! command -v esptool >/dev/null 2>&1; then
    echo "esptool 없음. 먼저 실행: . ~/.espressif_idf_env"
    exit 1
fi

list_ports() {
    ls /dev/cu.usbmodem* /dev/cu.wchusbserial* /dev/cu.SLAB_USBtoUART* 2>/dev/null
}

PORT="${1:-}"
if [ -z "$PORT" ]; then
    PORT=$(list_ports | head -1)
fi

if [ -z "$PORT" ]; then
    echo "ESP32 포트 없음. USB 케이블(데이터 지원) 확인."
    exit 1
fi

read_chip() {
    # 포트를 인자로 받아 flash-id 출력만 반환
    esptool --port "$1" --before default-reset --after no-reset flash-id 2>&1
}

echo "==================================================="
echo "  ESP32 Board Detection"
echo "==================================================="

# 포트가 데몬/재열거로 바뀌는 경우까지 3회 재시도
CHIP_OUT=""
for attempt in 1 2 3; do
    [ -z "$PORT" ] && PORT=$(list_ports | head -1)
    [ -z "$PORT" ] && { sleep 2; continue; }
    CHIP_OUT=$(read_chip "$PORT")
    echo "$CHIP_OUT" | grep -qi "Chip is" && break
    # 실패 시 새 포트로 갱신
    sleep 2
    NEW=$(list_ports | head -1)
    [ -n "$NEW" ] && PORT="$NEW"
done

# flash-id 가 실패하면 chip-id 로 재시도 (부트로더 모드 대응)
if ! echo "$CHIP_OUT" | grep -qiE "Chip type:|Chip is"; then
    CHIP_OUT=$(esptool --port "$PORT" --before default-reset --after no-reset chip-id 2>&1)
fi

echo "포트: $PORT"
echo

CHIP=$(echo "$CHIP_OUT" | grep -iE "Chip type:|Chip is" | head -1 | sed -E 's/.*Chip (type:|is) *//; s/ \(.*//')
FEATURES=$(echo "$CHIP_OUT" | grep -i "Features:" | sed -E 's/.*Features: *//')
CRYSTAL=$(echo "$CHIP_OUT" | grep -iE "Crystal frequency:|Crystal is" | sed -E 's/.*Crystal (frequency:|is) *//')
MAC=$(echo "$CHIP_OUT" | grep -i "MAC:" | head -1 | sed -E 's/.*MAC: *//; s/ *$//')
FLASH_SIZE=$(echo "$CHIP_OUT" | grep -i "Detected flash size:" | sed 's/.*Detected flash size: //')

if [ -z "$CHIP" ]; then
    echo "칩 읽기 실패. 보드가 플래시 모드가 아니거나, esp32agent 데몬이 포트를 점유 중일 수 있습니다."
    echo "  1) esp32agent daemon stop"
    echo "  2) 보드 USB를 다시 꽂기"
    echo "  3) 다시 실행"
    echo
    echo "--- esptool 원본 출력 ---"
    echo "$CHIP_OUT" | tail -8
    exit 1
fi

echo "[1/3] 칩 정보"
echo "  칩        : $CHIP"
echo "  기능      : ${FEATURES:-?}"
echo "  크리스탈  : ${CRYSTAL:-?}"
echo "  MAC       : ${MAC:-?}"
echo "  플래시    : ${FLASH_SIZE:-?}"
echo

echo "[2/3] PSRAM"
PSRAM="없음"
case "$FEATURES" in
    *PSRAM*) PSRAM="있음" ;;
esac
echo "  PSRAM     : $PSRAM"
echo

echo "[3/3] 파티션 테이블"
if [ -n "${IDF_PATH:-}" ] && [ -f "$IDF_PATH/components/partition_table/parttool.py" ]; then
    PT=$(python "$IDF_PATH/components/partition_table/parttool.py" --port "$PORT" \
         get_partition_info --partition-boot-default --info name 2>/dev/null | grep -E "^[a-z]" | head -10)
    if [ -n "$PT" ]; then
        echo "$PT" | sed 's/^/  /'
    else
        echo "  (파티션 정보 없음 - 공장 초기 상태이거나 미플래시)"
    fi
else
    echo "  (parttool.py 없음)"
fi
echo

echo "==================================================="
echo "  판정"
echo "==================================================="

case "$CHIP" in
    ESP32-S3*) FAMILY="ESP32-S3" ;;
    ESP32-C3*) FAMILY="ESP32-C3" ;;
    ESP32-C6*) FAMILY="ESP32-C6" ;;
    ESP32-P4*) FAMILY="ESP32-P4" ;;
    ESP32*)    FAMILY="ESP32" ;;
    *)         FAMILY="알 수 없음" ;;
esac
echo "  칩 계열    : $FAMILY"
echo "  플래시     : ${FLASH_SIZE:-?}"

if [ "$FAMILY" = "ESP32-S3" ]; then
    case "$FLASH_SIZE" in
        8MB|16MB|32MB|64MB) echo "  플래시 적합: OK — xiaozhi 파티션 사용 가능" ;;
        *)                  echo "  플래시 적합: 주의 — 파티션 재조정 필요" ;;
    esac
    case "$PSRAM" in
        "있음") echo "  xiaozhi    : 가능 (ESP32-S3 + PSRAM)" ;;
        "없음") echo "  xiaozhi    : 주의 — PSRAM 없음" ;;
    esac
fi

echo
echo "보드 모델 식별":
echo "  XIAO ESP32S3 Sense : PSRAM 있음 + 마이크/카메라"
echo "  XIAO ESP32S3 Plus  : PSRAM 있음 + 16MB 플래시"
echo "  XIAO ESP32S3 기본  : PSRAM 없음 + 8MB 플래시 + 오디오 없음"

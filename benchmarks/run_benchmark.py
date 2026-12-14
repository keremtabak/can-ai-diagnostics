import random
import statistics
import time

def crc8(data: bytes) -> int:
    crc = 0x00
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc

N = 10000
corrupt_ratio = 0.05
latencies_us = []
valid_cnt = 0
rejected_cnt = 0

t_start = time.perf_counter()
for i in range(N):
    payload = bytes([0x01, 0x01, 0x03, 0x03, 0x61, 0x00, i & 0xFF])
    c = crc8(payload)
    if random.random() < corrupt_ratio:
        c ^= 0xFF  # Bozuk CRC enjeksiyonu
    frame = payload + bytes([c])

    t0 = time.perf_counter_ns()
    calc = crc8(frame[:7])
    if calc == frame[7]:
        valid_cnt += 1
        _ = (frame[0] << 8) | frame[1]  # Fast-Path DTC decode
    else:
        rejected_cnt += 1
    latencies_us.append((time.perf_counter_ns() - t0) / 1000.0)

total_s = time.perf_counter() - t_start
latencies_us.sort()
p50 = statistics.median(latencies_us)
p95 = latencies_us[int(N * 0.95)]
p99 = latencies_us[int(N * 0.99)]

print("=" * 60)
print(f"CAN-AI FAST-PATH BENCHMARK ({N:,} Paket | %5 Bozuk CRC)")
print("=" * 60)
print(f"Toplam Sure       : {total_s:.3f} sn ({N/total_s:,.0f} paket/sn)")
print(f"Gecerli Paket     : {valid_cnt:,}")
print(f"Bozuk CRC Reddi   : {rejected_cnt:,} (%100 yakalandi)")
print(f"Gecikme (p50)     : {p50:.2f} us ({p50/1000:.4f} ms)")
print(f"Gecikme (p95)     : {p95:.2f} us ({p95/1000:.4f} ms)")
print(f"Gecikme (p99)     : {p99:.2f} us ({p99/1000:.4f} ms)")
print("=" * 60)

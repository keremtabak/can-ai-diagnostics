#include "can_proto.h"

/* Yardimci: 16-bit degeri 2 byte olarak (Little-Endian) yerlestir */
static void put_u16_le(uint8_t *dst, uint16_t val) {
    dst[0] = (uint8_t)(val & 0xFFU);
    dst[1] = (uint8_t)((val >> 8) & 0xFFU);
}

/* CRC-8 (Polinom: 0x07, Baslangic: 0x00) */
uint8_t can_crc8(const uint8_t *data, size_t len) {
    uint8_t crc = 0x00U;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (uint8_t b = 0; b < 8; b++) {
            if (crc & 0x80U) {
                crc = (uint8_t)((crc << 1) ^ 0x07U);
            } else {
                crc <<= 1;
            }
        }
    }
    return crc;
}

void can_pack_power(can_frame_t *frame, uint16_t voltage_mv, int16_t current_ma, uint16_t soc_x10, uint8_t seq) {
    frame->id = CAN_ID_POWER;
    frame->dlc = 8U;
    put_u16_le(&frame->data[0], voltage_mv);
    put_u16_le(&frame->data[2], (uint16_t)current_ma);
    put_u16_le(&frame->data[4], soc_x10);
    frame->data[6] = seq;
    frame->data[7] = can_crc8(frame->data, 7U);
}

void can_pack_thermal(can_frame_t *frame, int16_t batt_temp_x10, int16_t motor_temp_x10, int16_t inv_temp_x10, uint8_t seq) {
    frame->id = CAN_ID_THERMAL;
    frame->dlc = 8U;
    put_u16_le(&frame->data[0], (uint16_t)batt_temp_x10);
    put_u16_le(&frame->data[2], (uint16_t)motor_temp_x10);
    put_u16_le(&frame->data[4], (uint16_t)inv_temp_x10);
    frame->data[6] = seq;
    frame->data[7] = can_crc8(frame->data, 7U);
}

void can_pack_drive(can_frame_t *frame, uint16_t rpm, int16_t torque_x10, uint8_t state, uint8_t flags, uint8_t seq) {
    frame->id = CAN_ID_DRIVE;
    frame->dlc = 8U;
    put_u16_le(&frame->data[0], rpm);
    put_u16_le(&frame->data[2], (uint16_t)torque_x10);
    frame->data[4] = state;
    frame->data[5] = flags;
    frame->data[6] = seq;
    frame->data[7] = can_crc8(frame->data, 7U);
}

void can_pack_fault(can_frame_t *frame, uint16_t dtc_code, uint8_t severity, int16_t fault_val, uint8_t subcode, uint8_t seq) {
    frame->id = CAN_ID_FAULT;
    frame->dlc = 8U;
    put_u16_le(&frame->data[0], dtc_code);
    frame->data[2] = severity;
    put_u16_le(&frame->data[3], (uint16_t)fault_val);
    frame->data[5] = subcode;
    frame->data[6] = seq;
    frame->data[7] = can_crc8(frame->data, 7U);
}

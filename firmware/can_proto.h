#ifndef CAN_PROTO_H
#define CAN_PROTO_H

#include <stdint.h>
#include <stddef.h>

/* Standart 11-bit CAN Mesaj ID'leri */
#define CAN_ID_POWER    0x100U  /* Voltaj, Akim, Sarj (SoC) */
#define CAN_ID_THERMAL  0x101U  /* Batarya, Motor, Inverter Sicakligi */
#define CAN_ID_DRIVE    0x102U  /* Motor Devri (RPM), Tork, Sistem Durumu */
#define CAN_ID_FAULT    0x200U  /* Kritik Ariza (DTC) Bildirimi */

/* Ariza (DTC) Kodlari */
#define DTC_NONE            0x0000U
#define DTC_OVERTEMP_BATT   0x0101U  /* Batarya Asiri Isinma */
#define DTC_UNDERVOLTAGE    0x0102U  /* Kritik Dusuk Voltaj */
#define DTC_OVERCURRENT     0x0103U  /* Asiri Akim Cekimi */
#define DTC_MOTOR_OVERTEMP  0x0201U  /* Motor Asiri Isinma */

/* Sistem Calisma Durumlari */
#define SYS_STATE_OK        0x00U
#define SYS_STATE_WARNING   0x01U
#define SYS_STATE_SAFE_STOP 0x02U

/* 8-Byte Standart CAN Cercevesi */
typedef struct {
    uint32_t id;
    uint8_t  dlc;
    uint8_t  data[8];
} can_frame_t;

/* CRC-8 Hesaplama (Polinom: 0x07) */
uint8_t can_crc8(const uint8_t *data, size_t len);

/* Paketleme Fonksiyonlari */
void can_pack_power(can_frame_t *frame, uint16_t voltage_mv, int16_t current_ma, uint16_t soc_x10, uint8_t seq);
void can_pack_thermal(can_frame_t *frame, int16_t batt_temp_x10, int16_t motor_temp_x10, int16_t inv_temp_x10, uint8_t seq);
void can_pack_drive(can_frame_t *frame, uint16_t rpm, int16_t torque_x10, uint8_t state, uint8_t flags, uint8_t seq);
void can_pack_fault(can_frame_t *frame, uint16_t dtc_code, uint8_t severity, int16_t fault_val, uint8_t subcode, uint8_t seq);

#endif /* CAN_PROTO_H */

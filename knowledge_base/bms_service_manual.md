# 14S5P Li-Ion BMS ve Elektrikli Tahrik Sistemi Teknik Servis Kilavuzu

## Sistem Ozellikleri
- Batarya Mimarisi: 14S5P Li-Ion (Nominal: 51.8 V, Maksimum: 58.8 V, Kesme: 42.0 V)
- Dengeleme: Izoleli Pasif Dengeleme (2x100 Ohm 1W direnc grubu)
- Haberlesme: 11-bit CAN Bus (0x100 Guc, 0x101 Termal, 0x102 Surus, 0x200 Ariza)

## DTC 0x0101: DTC_OVERTEMP_BATT (Batarya Asiri Isinma)
- **Tetikleme Esigi:** Batarya sicakligi >= 60.0 C (Kritik: >= 80.0 C).
- **Siddet:** 3 (Kritik - SAFE_STOP).
- **Olasi Kok Nedenler:**
  1. Sogutma fani arizasi veya hava kanali tikanikligi.
  2. Pasif dengeleme direnclerinde (100 Ohm) surekli iletim (MOSFET kisa devresi).
  3. Ic direnci yukselmis arizali hucre grubu (termal kacak riski).
- **Acil Aksiyon Plani:**
  1. Ana kontaktoru (HV Relay) derhal ac ve araci SAFE_STOP moduna al.
  2. Batarya paketini yukten ayir, zorlamali hava sogutmasini maksimuma cikar.
  3. Sicaklik 45.0 C altina dusmeden sistemi yeniden baslatma.
  4. NTC sensor kablolarini ve dengeleme MOSFET'lerini multimetre ile kontrol et.

## DTC 0x0102: DTC_UNDERVOLTAGE (Kritik Dusuk Voltaj)
- **Tetikleme Esigi:** Paket voltaji <= 42.0 V (Hucre basina <= 3.0 V).
- **Siddet:** 3 (Kritik - SAFE_STOP).
- **Olasi Kok Nedenler:**
  1. Batarya sarjinin (SoC) tamamen tukenmesi.
  2. Yuksek akim cekimi altinda asiri gerilim dusumu (voltage sag).
  3. Seri baglantilardan (busbar/nikel serit) birinde gevseme veya yuksek temas direnci.
- **Acil Aksiyon Plani:**
  1. Derin desarj hasarini onlemek icin motor surucusunu (inverter) devre disi birak.
  2. Tum 14 seri grubun hucre voltajlarini tek tek olc (dengesizlik > 100 mV ise servis gerekir).
  3. Yalnizca dusuk akimli (0.2C) dengeli sarj ile paketi toparla.

## DTC 0x0103: DTC_OVERCURRENT (Asiri Akim Cekimi)
- **Tetikleme Esigi:** Paket akimi >= 25.0 A (Anlik pik >= 30.0 A).
- **Siddet:** 2 (Uyari - WARNING / Tork Kisitlama).
- **Olasi Kok Nedenler:**
  1. Motor fazlarinda veya inverter IGBT/MOSFET katinda kisa devre.
  2. Mekanik sıkisma (tekerlek/aktarma organinda kilitlenme) nedeniyle kalkis akimi artisi.
  3. Akim sensoru (Hall/Shunt) kalibrasyon sapmasi.
- **Acil Aksiyon Plani:**
  1. Inverter tork limitini %50 seviyesine dusur (Limp-Home modu).
  2. Akim 3 saniyeden uzun sure 30.0 A uzerinde kalirsa ana sigorta/kontaktor ile hatti kes.
  3. Motor faz direnclerini ve mekanik aktarma serbestligini kontrol et.

## DTC 0x0201: DTC_MOTOR_OVERTEMP (Motor Asiri Isinma)
- **Tetikleme Esigi:** Motor sargi sicakligi >= 95.0 C.
- **Siddet:** 2 (Uyari - Tork Kisitlama).
- **Olasi Kok Nedenler:**
  1. Uzun sureli yuksek tork / dusuk devir (yokus tirmanma) calismasi.
  2. Motor faz akim dengesizligi veya enkoder/Hall sensor aci kaymasi.
- **Acil Aksiyon Plani:**
  1. Motor gucunu kademeli olarak %40 azalt.
  2. Araci dusuk hizda sogutma turuna al veya guvenli alanda durdur.

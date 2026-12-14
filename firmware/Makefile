CC      = arm-none-eabi-gcc
SIZE    = arm-none-eabi-size
CFLAGS  = -mcpu=cortex-m4 -mthumb -O2 -Wall -Wextra -ffreestanding -nostdlib
LDFLAGS = -T stm32f4.ld -nostdlib -Wl,--gc-sections

SRCS    = startup.c main.c can_proto.c
TARGET  = build/firmware.elf

all: $(TARGET)

$(TARGET): $(SRCS) can_proto.h stm32f4.ld
	mkdir -p build
	$(CC) $(CFLAGS) $(SRCS) $(LDFLAGS) -o $(TARGET)
	$(SIZE) $(TARGET)

clean:
	rm -rf build

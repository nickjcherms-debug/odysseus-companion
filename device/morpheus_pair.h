// Pairing with the Morph app: a key made on the device, handed over as a QR code on its own screen.
#pragma once
#include <stdbool.h>

bool morpheus_pair_ensure(void);  // true once the device has its key; before Bluetooth starts
void morpheus_pair_tick(void);    // once a second: shows the code until the first phone has proved it holds the key

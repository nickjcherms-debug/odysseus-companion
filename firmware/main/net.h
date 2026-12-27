// Opening a secure connection takes several KB of internal RAM for a moment. Each one is opened in turn, because two or
// three at once (a minute after start-up, everything checks in) used up what was left.
#pragma once
void net_take(void);
void net_give(void);

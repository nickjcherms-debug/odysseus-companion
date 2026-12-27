// Host test for the Table game rules: cc ... game_test.c ../../main/game.c cJSON.c && ./a.out
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "game.h"

static uint32_t fixed = 15;  // roll() gives fixed % d + 1
static uint32_t rnd(void) { return fixed; }
static game_t g, h;

static const char *act(const char *json)
{
    cJSON *a = cJSON_Parse(json);
    assert(a);
    const char *why = game_apply(&g, a, rnd, 1000);
    cJSON_Delete(a);
    return why;
}
#define OK(j) assert(act(j) == NULL)

static void four(const char *mode)
{
    char j[400];
    snprintf(j, sizeof j, "{\"a\":\"new\",\"mode\":\"%s\",\"players\":[{\"name\":\"Nick\",\"color\":\"#ff4fa3\",\"me\":true},"
             "{\"name\":\"Kat\",\"color\":\"#55aaff\"},{\"name\":\"Sam\",\"color\":\"#ffcc33\"},{\"name\":\"Alex\",\"color\":\"#66dd88\"}]}", mode);
    OK(j);
}

int main(void)
{
    game_init(&g);
    assert(g.n == 4 && g.p[0].life == 40);

    four("standard");
    assert(g.p[3].life == 20);
    four("commander");
    assert(g.n == 4 && g.p[1].life == 40 && strlen(g.id) == 8);

    int v = game_version(&g);
    OK("{\"a\":\"life\",\"p\":\"kat\",\"n\":-6}");
    assert(g.p[1].life == 34 && game_version(&g) == v + 1);
    const char *why = act("{\"a\":\"life\",\"p\":\"Zed\",\"n\":-1}");
    assert(why && strcmp(why, "No player named Zed") == 0 && game_version(&g) == v + 1);

    OK("{\"a\":\"cmd\",\"p\":1,\"from\":\"me\",\"n\":21}");
    assert(g.p[1].out && g.p[1].life == 13 && g.p[1].cmd[0][0] == 21);

    four("commander");
    OK("{\"a\":\"cmdlife\",\"on\":false}");
    OK("{\"a\":\"cmd\",\"p\":2,\"from\":0,\"n\":21}");
    assert(g.p[2].life == 40 && g.p[2].out);

    four("commander");
    OK("{\"a\":\"cmd\",\"p\":2,\"from\":1,\"partner\":0,\"n\":11}");
    OK("{\"a\":\"cmd\",\"p\":2,\"from\":1,\"partner\":1,\"n\":11}");
    assert(!g.p[2].out && g.p[2].life == 18);

    OK("{\"a\":\"poison\",\"p\":3,\"n\":10}");
    assert(g.p[3].out);

    OK("{\"a\":\"token\",\"t\":\"monarch\",\"p\":2}");
    OK("{\"a\":\"token\",\"t\":\"monarch\",\"p\":\"me\"}");
    assert(g.monarch == 0);

    four("commander");
    for (int i = 0; i < 4; i++) OK("{\"a\":\"turn\"}");
    assert(g.turn == 0 && g.round == 2);
    OK("{\"a\":\"poison\",\"p\":1,\"n\":10}");
    OK("{\"a\":\"turn\"}");
    assert(g.turn == 2);  // Kat is out, so skipped

    four("commander");
    OK("{\"a\":\"life\",\"p\":0,\"n\":-1}");
    OK("{\"a\":\"life\",\"p\":0,\"n\":-2}");
    OK("{\"a\":\"life\",\"p\":0,\"n\":-3}");
    OK("{\"a\":\"undo\"}");
    assert(g.p[0].life == 37);
    for (int i = 0; i < 60; i++) OK("{\"a\":\"life\",\"p\":1,\"n\":-1}");
    int undone = 0;
    while (act("{\"a\":\"undo\"}") == NULL) undone++;
    assert(undone == 50 && g.p[1].life == 30 && strcmp(g.mode, "commander") == 0);

    four("commander");
    assert(act("{\"a\":\"undo\"}") != NULL);  // never back into the last game

    OK("{\"a\":\"roll\",\"d\":20,\"mod\":5}");
    assert(strcmp(g.last, "d20 + 5: 21") == 0);
    assert(act("{\"a\":\"roll\",\"d\":7}") != NULL);
    OK("{\"a\":\"pick\"}");
    OK("{\"a\":\"coin\"}");
    OK("{\"a\":\"day\"}");
    OK("{\"a\":\"day\"}");
    OK("{\"a\":\"day\"}");
    assert(g.day == 1);
    OK("{\"a\":\"day\",\"to\":2}");
    OK("{\"a\":\"day\",\"to\":2}");
    assert(g.day == 2);
    OK("{\"a\":\"timer\",\"s\":120}");
    assert(g.timer == 120 && g.timer_left == 120);
    assert(act("{\"a\":\"timer\",\"s\":900}") != NULL);
    assert(act("{\"a\":\"life\",\"p\":9,\"n\":1}") != NULL);
    assert(act("{\"a\":\"life\",\"p\":0,\"n\":\"x\"}") != NULL);
    assert(act("{\"a\":\"fly\"}") != NULL);

    OK("{\"a\":\"end\",\"winner\":\"sam\"}");
    assert(g.over && g.winner == 2);
    assert(act("{\"a\":\"life\",\"p\":0,\"n\":-1}") != NULL);  // the game is over

    OK("{\"a\":\"new\",\"mode\":\"dnd\",\"players\":[{\"name\":\"Brom\",\"hp\":30,\"slots\":[4,2],\"res\":[{\"name\":\"Rage\",\"max\":3}]}]}");
    assert(g.n == 1 && g.p[0].hp == 30 && g.p[0].max == 30);
    OK("{\"a\":\"temp\",\"p\":0,\"n\":5}");
    OK("{\"a\":\"hp\",\"p\":0,\"n\":-8}");
    assert(g.p[0].temp == 0 && g.p[0].hp == 27);
    OK("{\"a\":\"life\",\"p\":0,\"n\":50}");
    assert(g.p[0].hp == 30);
    OK("{\"a\":\"slot\",\"p\":0,\"lvl\":1,\"n\":-1}");
    assert(g.p[0].slots[0][0] == 1 && g.p[0].slots[0][1] == 4);
    for (int i = 0; i < 6; i++) act("{\"a\":\"slot\",\"p\":0,\"lvl\":1,\"n\":-1}");
    assert(g.p[0].slots[0][0] == 4);
    OK("{\"a\":\"slot\",\"p\":0,\"lvl\":1,\"n\":9}");
    assert(g.p[0].slots[0][0] == 0);
    OK("{\"a\":\"res\",\"p\":0,\"i\":0,\"n\":-1}");
    assert(g.p[0].res[0].cur == 2 && g.p[0].nres == 1);
    assert(act("{\"a\":\"new\",\"players\":[]}") != NULL);

    four("commander");
    OK("{\"a\":\"cmd\",\"p\":1,\"from\":\"me\",\"n\":4}");
    OK("{\"a\":\"token\",\"t\":\"initiative\",\"p\":3}");
    cJSON *s = game_to_json(&g);
    char *text = cJSON_PrintUnformatted(s);
    cJSON *back = cJSON_Parse(text);
    assert(game_from_json(&h, back));
    assert(strcmp(h.id, g.id) == 0 && h.v == g.v && h.n == 4 && h.initiative == 3 && h.p[1].cmd[0][0] == 4
           && h.p[1].life == 36 && h.p[0].me && strcmp(h.p[1].color, "#55aaff") == 0 && h.nlog == g.nlog);
    assert(memcmp(h.p, g.p, sizeof g.p) == 0);
    cJSON_Delete(s); cJSON_Delete(back); cJSON_free(text);
    cJSON *junk = cJSON_Parse("{\"id\":\"x\"}");
    assert(!game_from_json(&h, junk));
    cJSON_Delete(junk);

    puts("game tests pass");
    return 0;
}

/* Pin one grounded routing candidate in an isolated native replay. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <z3.h>

Z3_lbool Z3_optimize_check(Z3_context context, Z3_optimize optimizer,
                           unsigned count, Z3_ast const assumptions[]) {
    static unsigned calls;
    if (++calls != 1 || count) {
        fprintf(stderr, "Candidate rejected or additional search requested\n");
        _exit(41);
    }
    const char *query = Z3_optimize_to_string(context, optimizer);
    FILE *original = fopen(getenv("M02_FORMULA"), "rb");
    if (!original) _exit(42);
    for (; *query; ++query)
        if (fgetc(original) != (unsigned char)*query) _exit(43);
    if (fgetc(original) != EOF || ferror(original)) _exit(43);
    fclose(original);

    FILE *values = fopen(getenv("M02_ASSIGNMENT"), "r");
    if (!values) _exit(44);
    char *line = NULL;
    size_t capacity = 0;
    Z3_sort sort = Z3_mk_int_sort(context);
    Z3_inc_ref(context, Z3_sort_to_ast(context, sort));
    while (getline(&line, &capacity, values) > 0) {
        size_t length = strlen(line);
        if (length < 4 || line[1] != '\t' || line[length-1] != '\n' ||
            (line[0] != '0' && line[0] != '1')) _exit(45);
        line[length-1] = 0;
        Z3_ast variable = Z3_mk_const(context, Z3_mk_string_symbol(context, line+2), sort);
        Z3_inc_ref(context, variable);
        Z3_ast value = Z3_mk_int(context, line[0]-'0', sort);
        Z3_inc_ref(context, value);
        Z3_optimize_assert(context, optimizer, Z3_mk_eq(context, variable, value));
        Z3_dec_ref(context, value);
        Z3_dec_ref(context, variable);
    }
    if (ferror(values)) _exit(46);
    free(line);
    fclose(values);
    Z3_dec_ref(context, Z3_sort_to_ast(context, sort));
    Z3_lbool (*check)(Z3_context,Z3_optimize,unsigned,Z3_ast const*) =
        dlsym(RTLD_NEXT, "Z3_optimize_check");
    if (!check || check(context, optimizer, count, assumptions) != Z3_L_TRUE) _exit(47);
    fprintf(stderr, "Native solver accepted the grounded assignment\n");
    return Z3_L_TRUE;
}

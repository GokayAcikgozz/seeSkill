/* El ile yazılmış config.h: x86_64-linux-musl statik, wasm32-wasi (WebAssembly) ve x86_64-windows-gnu (zig cc) */
#ifndef LDWG_CONFIG_H
#define LDWG_CONFIG_H

#define AX_STRCASECMP_HEADER <strings.h>
#define DXF_PRECISION 16
#define GEOJSON_PRECISION 6
#define IS_RELEASE 1
#define USE_WRITE 1
#define LIBREDWG_SO_VERSION "0:15:0"
#define PACKAGE_BUGREPORT "libredwg@gnu.org"
#define PACKAGE_NAME "LibreDWG"
#define PACKAGE_TARNAME "libredwg"
#define PACKAGE_URL "https://savannah.gnu.org/projects/libredwg/"
#define PRI_SIZE_T_MODIFIER "z"
#define SIZEOF_SIZE_T 8
#define STDC_HEADERS 1
#define HAVE_C99 1
#define HAVE_C11 1
#define HAVE__BOOL 1

#define HAVE_ATTRIBUTE_VISIBILITY_DEFAULT 1
#define HAVE_FUNC_ATTRIBUTE_ALIGNED 1
#define HAVE_FUNC_ATTRIBUTE_FORMAT 1
#define HAVE_FUNC_ATTRIBUTE_MALLOC 1
#define HAVE_FUNC_ATTRIBUTE_NORETURN 1
#define HAVE_FUNC_ATTRIBUTE_RETURNS_NONNULL 1

#define HAVE_CTYPE_H 1
#define HAVE_FLOAT_H 1
#define HAVE_INTTYPES_H 1
#define HAVE_LIMITS_H 1
#define HAVE_STDDEF_H 1
#define HAVE_STDINT_H 1
#define HAVE_STDIO_H 1
#define HAVE_STDLIB_H 1
#define HAVE_STRINGS_H 1
#define HAVE_STRING_H 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TYPES_H 1
#define HAVE_WCHAR_H 1
#define HAVE_WCTYPE_H 1
#define HAVE_FLOOR 1
#define HAVE_SQRT 1
#define HAVE_LIBM 1
#define HAVE_MALLOC 1
#define HAVE_REALLOC 1
#define HAVE_MEMCHR 1
#define HAVE_MEMMOVE 1
#define HAVE_STRCHR 1
#define HAVE_STRRCHR 1
#define HAVE_STRSTR 1
#define HAVE_STRTOL 1
#define HAVE_STRTOLL 1
#define HAVE_STRTOUL 1
#define HAVE_STRTOULL 1
#define HAVE_STRNLEN 1
#define HAVE_WCSCMP 1
#define HAVE_WCSCPY 1
#define HAVE_WCSLEN 1
#define HAVE_WCSNLEN 1
#define HAVE_WCSSTR 1

#ifdef __linux__
#define HAVE_ALLOCA 1
#define HAVE_ALLOCA_H 1
#define HAVE_BASENAME 1
#define HAVE_LIBGEN_H 1
#define HAVE_DLFCN_H 1
#define HAVE_ENDIAN_H 1
#define HAVE_BYTESWAP_H 1
#define HAVE_BE64TOH 1
#define HAVE_HTOBE16 1
#define HAVE_HTOBE32 1
#define HAVE_HTOBE64 1
#define HAVE_HTOLE32 1
#define HAVE_HTOLE64 1
#define HAVE_LE16TOH 1
#define HAVE_LE32TOH 1
#define HAVE_LE64TOH 1
#define HAVE_GETOPT_H 1
#define HAVE_GETOPT_LONG 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_GMTIME_R 1
#define HAVE_MALLOC_H 1
#define HAVE_MEMMEM 1
#define HAVE_SCANDIR 1
#define HAVE_SETENV 1
#define HAVE_STRCASECMP 1
#define HAVE_STRCASESTR 1
#define HAVE_SYS_MMAN_H 1
#define HAVE_SYS_PARAM_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_UNISTD_H 1
#define HAVE_SINCOS 1
#define _GNU_SOURCE 1
#elif defined(__wasi__) /* WebAssembly (zig wasm32-wasi): wasi-libc musl tabanlı; mmap yok */
#define HAVE_ALLOCA 1
#define HAVE_ALLOCA_H 1
#define HAVE_BASENAME 1
#define HAVE_LIBGEN_H 1
#define HAVE_ENDIAN_H 1
#define HAVE_BE64TOH 1
#define HAVE_HTOBE16 1
#define HAVE_HTOBE32 1
#define HAVE_HTOBE64 1
#define HAVE_HTOLE32 1
#define HAVE_HTOLE64 1
#define HAVE_LE16TOH 1
#define HAVE_LE32TOH 1
#define HAVE_LE64TOH 1
#define HAVE_GETOPT_H 1
#define HAVE_GETOPT_LONG 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_GMTIME_R 1
#define HAVE_MEMMEM 1
#define HAVE_SETENV 1
#define HAVE_STRCASECMP 1
#define HAVE_STRCASESTR 1
#define HAVE_SYS_PARAM_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_UNISTD_H 1
#define _GNU_SOURCE 1
#else /* mingw (zig x86_64-windows-gnu) */
#define HAVE_ALLOCA 1
#define HAVE_MALLOC_H 1
#define HAVE_DIRECT_H 1
#define HAVE_GETOPT_H 1
#define HAVE_GETOPT_LONG 1
#define HAVE_GETTIMEOFDAY 1
#define HAVE_SYS_TIME_H 1
#define HAVE_UNISTD_H 1
#define HAVE_STRCASECMP 1
#define HAVE_LIBGEN_H 1
#define HAVE_BASENAME 1
#endif

#define LT_OBJDIR ".libs/"
#define STACK_DIRECTION -1

#endif

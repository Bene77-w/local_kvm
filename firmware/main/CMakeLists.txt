idf_component_register(
    SRCS "main.c" "ch9329.c" "hid_tinyusb.c"
    INCLUDE_DIRS "."
)

target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror)

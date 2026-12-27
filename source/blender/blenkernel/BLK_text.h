/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct Main;
struct Text;
struct TextLine;

#include "BLD_compiler_attrs.hh"
#include "BLD_sys_types.hh"

/**
 * \note caller must handle `compiled` member.
 */
void BLK_text_free_lines(struct Text *text);
struct Text *BLK_text_add(struct Main *bmain, const char *name);
/**
 * Use to a valid UTF8 sequences.
 * this function replaces extended ASCII characters.
 */
int txt_extended_ascii_as_utf8(char **str);
bool BLK_text_reload(struct Text *text);
/**
 * Load a text file.
 *
 * \param is_internal: If \a true, this text data-block only exists in memory,
 * not as a file on disk.
 *
 * \note text data-blocks have no real user but have 'fake user' enabled by default
 */
struct Text *BLK_text_load_ex(struct Main *bmain,
                              const char *filepath,
                              const char *relbase,
                              bool is_internal) ATTR_NONNULL(1, 2, 3);
/**
 * Load a text file.
 *
 * \note Text data-blocks have no user by default, only the 'real user' flag.
 */
struct Text *BLK_text_load(struct Main *bmain, const char *filepath, const char *relbase)
    ATTR_NONNULL(1, 2, 3);
void BLK_text_clear(struct Text *text) ATTR_NONNULL(1);
void BLK_text_write(struct Text *text, const char *str, int str_len) ATTR_NONNULL(1, 2);
/**
 * \return codes:
 * -  0 if filepath on disk is the same or Text is in memory only.
 * -  1 if filepath has been modified on disk since last local edit.
 * -  2 if filepath on disk has been deleted.
 * - -1 is returned if an error occurs.
 */
int BLK_text_file_modified_check(const struct Text *text);
void BLK_text_file_modified_ignore(struct Text *text);

char *txt_to_buf(struct Text *text, size_t *r_buf_strlen)
    ATTR_NONNULL(1, 2) ATTR_WARN_UNUSED_RESULT ATTR_RETURNS_NONNULL;
void txt_clean_text(struct Text *text);
void txt_order_cursors(struct Text *text, bool reverse);
bool txt_has_sel(const struct Text *text);
int txt_get_span(const struct TextLine *from, const struct TextLine *to);
void txt_move_eof(struct Text *text, bool sel);
/**
 * Moves to a certain byte in a line, not a certain UTF8-character.
 */
void txt_move_to(struct Text *text, unsigned int line, unsigned int ch, bool sel);
void txt_pop_sel(struct Text *text);
void txt_sel_all(struct Text *text);
void txt_sel_set(struct Text *text, int startl, int startc, int endl, int endc);
char *txt_sel_to_buf(const struct Text *text, size_t *r_buf_strlen);
/**
 * \param in_buffer: UTF8 encoded text, invalid UTF8 byte-sequences are handled gracefully.
 */
void txt_insert_buf(struct Text *text, const char *in_buffer, int in_buffer_len)
    ATTR_NONNULL(1, 2);
void txt_split_curline(struct Text *text);
bool txt_add_raw_char(struct Text *text, unsigned int add);

/**
 * Utility functions, could be moved somewhere more generic but are python/text related.
 */
int text_check_bracket(char ch);
bool text_check_delim(char ch);
bool text_check_digit(char ch);
bool text_check_identifier(char ch);
bool text_check_identifier_nodigit(char ch);
bool text_check_whitespace(char ch);
int text_find_identifier_start(const char *str, int i);

/* -------------------------------------------------------------------- */
/** \name Character Classification
 *
 * Defined in `bpy_interface.cc` (not ideal).
 * \{ */

extern int text_check_identifier_unicode(unsigned int ch);
extern int text_check_identifier_nodigit_unicode(unsigned int ch);

/** \} */

}  // namespace blinder

/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * Some really low-level file operations.
 */

#include <cstdio>
#include <cstdlib>
#include <sys/types.h>

#include <sys/stat.h>

#if defined(__NetBSD__) || defined(__OpenBSD__) || defined(__DragonFly__) || defined(__HAIKU__)
/* Other modern unix OS's should probably use this also. */
#  include <sys/statvfs.h>
#  define USE_STATFS_STATVFS
#endif

#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__) || \
    defined(__DragonFly__)
/* For statfs */
#  include <sys/mount.h>
#  include <sys/param.h>
#endif

#if defined(__linux__) || defined(__hpux) || defined(__GNU__) || defined(__GLIBC__)
#  include <sys/vfs.h>
#endif

#include <cstring>
#include <fcntl.h>

#  include <pwd.h>
#  include <sys/ioctl.h>
#  include <unistd.h>

/* lib includes */
#include "MEM_guardedalloc.h"

#include "BLD_fileops.hh"
#include "BLD_linklist.hh"
#include "BLD_path_utils.hh"
#include "BLD_string.hh"
#include "BLD_threads.hh"
#include "BLD_utildefines.hh"

namespace blinder {

/* NOTE: The implementation for Apple lives in storage_apple.mm. */
#if !defined(__APPLE__)
bool BLD_change_working_dir(const char *dir)
{
  BLD_assert(BLD_thread_is_main());

  if (!BLD_is_dir(dir)) {
    return false;
  }
  return chdir(dir) == 0;
}

char *BLD_current_working_dir(char *dir, const size_t maxncpy)
{
  return getcwd(dir, maxncpy);
}
#endif /* !defined (__APPLE__) */

const char *BLD_dir_home()
{
  const char *home_dir;

  /* Return the users home directory with a fallback when the environment variable isn't set.
   * Failure to access `$HOME` is rare but possible, see: #2931.
   *
   * Any errors accessing home is likely caused by a broken/unsupported configuration,
   * nevertheless, failing to null check would crash which makes the error difficult
   * for users troubleshoot. */
  home_dir = BLD_getenv("HOME");
  if (home_dir == nullptr) {
    if (const passwd *pwuser = getpwuid(getuid())) {
      home_dir = pwuser->pw_dir;
    }
  }

  return home_dir;
}

double BLD_dir_free_space(const char *dir)
{

#  ifdef USE_STATFS_STATVFS
  struct statvfs disk;
#  else
  struct statfs disk;
#  endif

  char dirname[FILE_MAXDIR], *slash;
  int len = strlen(dir);

  if (len >= FILE_MAXDIR) {
    /* path too long */
    return -1;
  }

  memcpy(dirname, dir, len + 1);

  if (len) {
    slash = strrchr(dirname, '/');
    if (slash) {
      slash[1] = '\0';
    }
  }
  else {
    dirname[0] = '/';
    dirname[1] = '\0';
  }

#  if defined(USE_STATFS_STATVFS)
  if (statvfs(dirname, &disk)) {
    return -1;
  }
#  elif defined(USE_STATFS_4ARGS)
  if (statfs(dirname, &disk, sizeof(struct statfs), 0)) {
    return -1;
  }
#  else
  if (statfs(dirname, &disk)) {
    return -1;
  }
#  endif

  return double(disk.f_bsize) * double(disk.f_bfree);
}

int64_t BLD_ftell(FILE *stream)
{
  return ftell(stream);
}

int BLD_fseek(FILE *stream, int64_t offset, int whence)
{
  return fseek(stream, offset, whence);
}

int64_t BLD_lseek(int fd, int64_t offset, int whence)
{
  return lseek(fd, offset, whence);
}

size_t BLD_file_descriptor_size(int file)
{
  BLD_stat_t st;
  if ((file < 0) || (BLD_fstat(file, &st) == -1)) {
    return -1;
  }
  return st.st_size;
}

size_t BLD_file_size(const char *path)
{
  BLD_stat_t stats;
  if (BLD_stat(path, &stats) == -1) {
    return -1;
  }
  return stats.st_size;
}

/* Return file attributes. Apple version of this function is defined in storage_apple.mm */
#ifndef __APPLE__
eFileAttributes BLD_file_attributes(const char *path)
{
  int ret = 0;


  UNUSED_VARS(path);

  /* TODO:
   * If Immutable set FILE_ATTR_READONLY
   * If Archived set FILE_ATTR_ARCHIVE
   */
  return eFileAttributes(ret);
}
#endif

#ifndef __APPLE__ /* Apple version is defined in `storage_apple.mm`. */
bool BLD_file_alias_target(const char *filepath,
                           /* This parameter can only be `const` on Linux since
                            * redirection is not supported there.
                            * NOLINTNEXTLINE: readability-non-const-parameter. */
                           char r_targetpath[FILE_MAXDIR])
{
  UNUSED_VARS(r_targetpath, filepath);
  /* File-based redirection not supported. */
  return false;
}
#endif

int BLD_file_stat_mode(const char *path)
{
  struct stat st;
  BLD_assert(!BLD_path_is_rel(path));
  if (stat(path, &st)) {
    return 0;
  }
  return (st.st_mode);
}

bool BLD_exists(const char *path)
{
  return BLD_file_stat_mode(path) != 0;
}

int BLD_fstat(int fd, struct stat *buffer)
{
  return fstat(fd, buffer);
}

int BLD_stat(const char *path, struct stat *buffer)
{
  return stat(path, buffer);
}

bool BLD_is_dir(const char *path)
{
  return S_ISDIR(BLD_file_stat_mode(path));
}

bool BLD_is_file(const char *path)
{
  const int mode = BLD_file_stat_mode(path);
  return (mode && !S_ISDIR(mode));
}

void *BLD_file_read_data_as_mem_from_handle(FILE *fp,
                                            bool read_size_exact,
                                            size_t pad_bytes,
                                            size_t *r_size)
{
  /* NOTE: Used for both text and binary file reading. */

  BLD_stat_t st;
  if (BLD_fstat(fileno(fp), &st) == -1) {
    return nullptr;
  }
  if (S_ISDIR(st.st_mode)) {
    return nullptr;
  }
  if (BLD_fseek(fp, 0L, SEEK_END) == -1) {
    return nullptr;
  }
  /* Don't use the 'st_size' because it may be the symlink. */
  const long int filelen = BLD_ftell(fp);
  if (filelen == -1) {
    return nullptr;
  }
  if (BLD_fseek(fp, 0L, SEEK_SET) == -1) {
    return nullptr;
  }

  void *mem = MEM_new_uninitialized(filelen + pad_bytes, __func__);
  if (mem == nullptr) {
    return nullptr;
  }

  const long int filelen_read = fread(mem, 1, filelen, fp);
  if ((filelen_read < 0) || ferror(fp)) {
    MEM_delete_void(mem);
    return nullptr;
  }

  if (read_size_exact) {
    if (filelen_read != filelen) {
      MEM_delete_void(mem);
      return nullptr;
    }
  }
  else {
    if (filelen_read < filelen) {
      mem = MEM_realloc_uninitialized(mem, filelen_read + pad_bytes);
      if (mem == nullptr) {
        return nullptr;
      }
    }
  }

  *r_size = filelen_read;

  return mem;
}

char *BLD_file_read_text_as_mem(const char *filepath, size_t pad_bytes, size_t *r_size)
{
  FILE *fp = BLD_fopen(filepath, "r");
  char *mem = nullptr;
  if (fp) {
    mem = static_cast<char *>(BLD_file_read_data_as_mem_from_handle(fp, false, pad_bytes, r_size));
    fclose(fp);
  }
  return mem;
}

void *BLD_file_read_binary_as_mem(const char *filepath, size_t pad_bytes, size_t *r_size)
{
  FILE *fp = BLD_fopen(filepath, "rb");
  void *mem = nullptr;
  if (fp) {
    mem = BLD_file_read_data_as_mem_from_handle(fp, true, pad_bytes, r_size);
    fclose(fp);
  }
  return mem;
}

char *BLD_file_read_text_as_mem_with_newline_as_nil(const char *filepath,
                                                    bool trim_trailing_space,
                                                    size_t pad_bytes,
                                                    size_t *r_size)
{
  char *mem = BLD_file_read_text_as_mem(filepath, pad_bytes, r_size);
  if (mem != nullptr) {
    char *mem_end = mem + *r_size;
    if (pad_bytes != 0) {
      *mem_end = '\0';
    }
    for (char *p = mem, *p_next; p != mem_end; p = p_next) {
      p_next = static_cast<char *>(memchr(p, '\n', mem_end - p));
      if (p_next != nullptr) {
        if (trim_trailing_space) {
          for (char *p_trim = p_next - 1; p_trim > p && ELEM(*p_trim, ' ', '\t'); p_trim--) {
            *p_trim = '\0';
          }
        }
        *p_next = '\0';
        p_next++;
      }
      else {
        p_next = mem_end;
      }
    }
  }
  return mem;
}

LinkNode *BLD_file_read_as_lines(const char *filepath)
{
  FILE *fp = BLD_fopen(filepath, "r");
  LinkNodePair lines = {nullptr, nullptr};
  char *buf;
  size_t size;

  if (!fp) {
    return nullptr;
  }

  BLD_fseek(fp, 0, SEEK_END);
  size = size_t(BLD_ftell(fp));
  BLD_fseek(fp, 0, SEEK_SET);

  if (size == size_t(-1)) [[unlikely]] {
    fclose(fp);
    return nullptr;
  }

  buf = MEM_new_array_zeroed<char>(size, "file_as_lines");
  if (buf) {
    size_t i, last = 0;

    /*
     * size = because on win32 reading
     * all the bytes in the file will return
     * less bytes because of `CRNL` changes.
     */
    size = fread(buf, 1, size, fp);
    for (i = 0; i <= size; i++) {
      if (i == size || buf[i] == '\n') {
        char *line = BLD_strdupn(&buf[last], i - last);
        BLD_linklist_append(&lines, line);
        last = i + 1;
      }
    }

    MEM_delete(buf);
  }

  fclose(fp);

  return lines.list;
}

void BLD_file_free_lines(LinkNode *lines)
{
  BLD_linklist_freeN(lines);
}

bool BLD_file_older(const char *file1, const char *file2)
{
  BLD_stat_t st1, st2;
  if (BLD_stat(file1, &st1)) {
    return false;
  }
  if (BLD_stat(file2, &st2)) {
    return false;
  }
  return (st1.st_mtime < st2.st_mtime);
}

}  // namespace blinder

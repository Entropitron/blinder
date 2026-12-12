/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blinder {
struct bNodeSocket;
}

namespace blinder::nodes::eval_log {
class NodeTreeLogger;
}

namespace blinder::compositor {

class Result;
class Context;

void log_result(Context &context,
                nodes::eval_log::NodeTreeLogger &logger,
                const bNodeSocket &socket,
                const Result &result);

}  // namespace blinder::compositor

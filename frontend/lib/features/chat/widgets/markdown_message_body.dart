import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../../../design_system/design_system.dart';

/// Fast, zero-bloat structured Markdown renderer designed for smooth 60fps SSE streaming:
/// supports fenced code blocks with inline copy, headings, lists, blockquotes,
/// horizontal rules, inline code, bold, italic, and strikethrough.
class MarkdownMessageBody extends StatelessWidget {
  const MarkdownMessageBody({
    super.key,
    required this.markdown,
    required this.copyLabel,
    required this.copiedLabel,
  });

  final String markdown;
  final String copyLabel;
  final String copiedLabel;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final blocks = _parseBlocks(markdown);

    return SelectionArea(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (var i = 0; i < blocks.length; i++) ...[
            if (i > 0) const SizedBox(height: 8),
            _buildBlock(context, spec, blocks[i]),
          ],
        ],
      ),
    );
  }

  Widget _buildBlock(BuildContext context, AppThemeSpec spec, _MdBlock block) {
    switch (block.kind) {
      case _MdKind.code:
        return _CodeBlockIsland(
          language: block.meta ?? 'code',
          code: block.text,
          copyLabel: copyLabel,
          copiedLabel: copiedLabel,
        );
      case _MdKind.heading:
        final level = block.level.clamp(1, 3);
        final size = switch (level) {
          1 => 19.0,
          2 => 16.5,
          _ => 14.8,
        };
        return Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Text.rich(
            _parseInline(
              block.text,
              spec,
              TextStyle(
                color: spec.textColor,
                fontSize: size,
                fontWeight: FontWeight.w800,
                height: 1.35,
              ),
            ),
          ),
        );
      case _MdKind.quote:
        return Container(
          padding: const EdgeInsets.fromLTRB(12, 6, 10, 6),
          decoration: BoxDecoration(
            color: spec.headerColor.withValues(alpha: 0.35),
            border: Border(
              left: BorderSide(color: spec.accentColor, width: 3),
            ),
            borderRadius: const BorderRadius.horizontal(
              right: Radius.circular(8),
            ),
          ),
          child: Text.rich(
            _parseInline(
              block.text,
              spec,
              TextStyle(
                color: spec.subtextColor,
                fontSize: 13.8,
                fontStyle: FontStyle.italic,
                height: 1.48,
              ),
            ),
          ),
        );
      case _MdKind.listItem:
        return Padding(
          padding: const EdgeInsets.only(left: 6),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 1, right: 8),
                child: Text(
                  block.meta ?? '•',
                  style: TextStyle(
                    color: spec.accentColor,
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              Expanded(
                child: Text.rich(
                  _parseInline(
                    block.text,
                    spec,
                    TextStyle(
                      color: spec.textColor,
                      fontSize: 14,
                      height: 1.5,
                    ),
                  ),
                ),
              ),
            ],
          ),
        );
      case _MdKind.divider:
        return Divider(color: spec.borderColor, height: 14, thickness: 1);
      case _MdKind.paragraph:
        return Text.rich(
          _parseInline(
            block.text,
            spec,
            TextStyle(color: spec.textColor, fontSize: 14, height: 1.52),
          ),
        );
    }
  }

  static List<_MdBlock> _parseBlocks(String src) {
    final lines = src.replaceAll('\r\n', '\n').split('\n');
    final out = <_MdBlock>[];
    final para = <String>[];
    var inCode = false;
    var codeLang = '';
    final codeLines = <String>[];

    void flushPara() {
      if (para.isEmpty) return;
      out.add(_MdBlock(_MdKind.paragraph, para.join('\n').trim()));
      para.clear();
    }

    for (final line in lines) {
      final trimmed = line.trim();
      if (trimmed.startsWith('```')) {
        if (!inCode) {
          flushPara();
          inCode = true;
          codeLang = trimmed.substring(3).trim();
          codeLines.clear();
        } else {
          out.add(
            _MdBlock(
              _MdKind.code,
              codeLines.join('\n'),
              meta: codeLang.isEmpty ? 'code' : codeLang,
            ),
          );
          inCode = false;
          codeLang = '';
          codeLines.clear();
        }
        continue;
      }

      if (inCode) {
        codeLines.add(line);
        continue;
      }

      if (trimmed.isEmpty) {
        flushPara();
        continue;
      }

      if (trimmed == '---' || trimmed == '***') {
        flushPara();
        out.add(const _MdBlock(_MdKind.divider, ''));
        continue;
      }

      final heading = RegExp(r'^(#{1,3})\s+(.+)$').firstMatch(trimmed);
      if (heading != null) {
        flushPara();
        out.add(
          _MdBlock(
            _MdKind.heading,
            heading.group(2)!,
            level: heading.group(1)!.length,
          ),
        );
        continue;
      }

      if (trimmed.startsWith('> ')) {
        flushPara();
        out.add(_MdBlock(_MdKind.quote, trimmed.substring(2)));
        continue;
      }

      final bullet = RegExp(r'^[-*•]\s+(.+)$').firstMatch(trimmed);
      if (bullet != null) {
        flushPara();
        out.add(_MdBlock(_MdKind.listItem, bullet.group(1)!, meta: '•'));
        continue;
      }

      final ordered = RegExp(r'^(\d+\.)\s+(.+)$').firstMatch(trimmed);
      if (ordered != null) {
        flushPara();
        out.add(
          _MdBlock(_MdKind.listItem, ordered.group(2)!, meta: ordered.group(1)),
        );
        continue;
      }

      para.add(line);
    }

    if (inCode && codeLines.isNotEmpty) {
      out.add(
        _MdBlock(
          _MdKind.code,
          codeLines.join('\n'),
          meta: codeLang.isEmpty ? 'code' : codeLang,
        ),
      );
    }
    flushPara();
    return out;
  }

  static final RegExp _inlineRe = RegExp(
    r'(`[^`\n]+`|\*\*[^*\n]+\*\*|~~[^~\n]+~~|\*[^*\n]+\*|\[[^\]]+\]\([^\)]+\))',
  );

  static TextSpan _parseInline(
    String text,
    AppThemeSpec spec,
    TextStyle base,
  ) {
    final spans = <InlineSpan>[];
    var cursor = 0;

    for (final m in _inlineRe.allMatches(text)) {
      if (m.start > cursor) {
        spans.add(TextSpan(text: text.substring(cursor, m.start), style: base));
      }
      final tok = m.group(0)!;
      if (tok.startsWith('`') && tok.endsWith('`')) {
        spans.add(
          TextSpan(
            text: ' ${tok.substring(1, tok.length - 1)} ',
            style: base.copyWith(
              fontFamily: 'monospace',
              fontSize: (base.fontSize ?? 14) - 1,
              color: spec.accentColor,
              backgroundColor: spec.headerColor.withValues(alpha: 0.72),
            ),
          ),
        );
      } else if (tok.startsWith('**') && tok.endsWith('**')) {
        spans.add(
          TextSpan(
            text: tok.substring(2, tok.length - 2),
            style: base.copyWith(fontWeight: FontWeight.w700),
          ),
        );
      } else if (tok.startsWith('~~') && tok.endsWith('~~')) {
        spans.add(
          TextSpan(
            text: tok.substring(2, tok.length - 2),
            style: base.copyWith(decoration: TextDecoration.lineThrough),
          ),
        );
      } else if (tok.startsWith('*') && tok.endsWith('*')) {
        spans.add(
          TextSpan(
            text: tok.substring(1, tok.length - 1),
            style: base.copyWith(fontStyle: FontStyle.italic),
          ),
        );
      } else if (tok.startsWith('[')) {
        final closeBracket = tok.indexOf('](');
        if (closeBracket > 1) {
          final label = tok.substring(1, closeBracket);
          spans.add(
            TextSpan(
              text: label,
              style: base.copyWith(
                color: spec.accentColor,
                decoration: TextDecoration.underline,
              ),
            ),
          );
        }
      }
      cursor = m.end;
    }

    if (cursor < text.length) {
      spans.add(TextSpan(text: text.substring(cursor), style: base));
    }
    return TextSpan(children: spans, style: base);
  }
}

enum _MdKind { paragraph, code, heading, quote, listItem, divider }

class _MdBlock {
  const _MdBlock(this.kind, this.text, {this.meta, this.level = 1});
  final _MdKind kind;
  final String text;
  final String? meta;
  final int level;
}

class _CodeBlockIsland extends StatelessWidget {
  const _CodeBlockIsland({
    required this.language,
    required this.code,
    required this.copyLabel,
    required this.copiedLabel,
  });

  final String language;
  final String code;
  final String copyLabel;
  final String copiedLabel;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Container(
      decoration: BoxDecoration(
        color: spec.backgroundColor.withValues(alpha: spec.isDark ? 0.82 : 0.92),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.fromLTRB(12, 5, 6, 5),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.65),
              borderRadius: const BorderRadius.vertical(
                top: Radius.circular(13),
              ),
              border: Border(bottom: BorderSide(color: spec.borderColor)),
            ),
            child: Row(
              children: [
                Text(
                  language,
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 11.5,
                    fontFamily: 'monospace',
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const Spacer(),
                DsButton(
                  label: copyLabel,
                  feedbackLabel: copiedLabel,
                  icon: Icons.copy_rounded,
                  variant: DsButtonVariant.ghost,
                  compact: true,
                  onPressed: () => Clipboard.setData(ClipboardData(text: code)),
                ),
              ],
            ),
          ),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.all(12),
            child: Text(
              code,
              style: TextStyle(
                color: spec.textColor,
                fontFamily: 'monospace',
                fontSize: 12.8,
                height: 1.45,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

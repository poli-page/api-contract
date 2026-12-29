; What census.py reads in a Ruby file, by capture name:
; @declared a class or module; @owner with its @method and @params, @renamed (an alias) or @base;
; @symbol a module function; @code with its @value, a string constant. census.py reads which methods
; are private.

(class name: (_) @declared)
(module name: (_) @declared)

(_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (method name: (_) @method parameters: (_)? @params)))
; `public def x`, `private def x`
(_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call arguments: (argument_list
    (method name: (_) @method parameters: (_)? @params)))))

(_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (alias name: (_) @renamed)))
((_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call
    method: (identifier) @call arguments: (argument_list . (_) @renamed))))
  (#eq? @call "alias_method"))
; `public alias_method :x, :y`; `private` and `protected` hide the new name
((_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call method: (identifier) @wrapper arguments: (argument_list (call
    method: (identifier) @call arguments: (argument_list . (_) @renamed))))))
  (#not-eq? @wrapper "private")
  (#not-eq? @wrapper "protected")
  (#eq? @call "alias_method"))

(class name: (_) @owner superclass: (superclass (_) @base))
((_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call
    method: (identifier) @call
    arguments: (argument_list [(constant) (scope_resolution)] @base))))
  (#match? @call "^(include|prepend)$"))

(singleton_method name: (_) @symbol)
(module body: (body_statement (method name: (_) @symbol)))

(assignment left: (constant) @code right: (string (string_content) @value))
((assignment left: (constant) @code
  right: (call receiver: (string (string_content) @value) method: (identifier) @call))
  (#eq? @call "freeze"))

; A client member that is no method and no field of an options type.
((_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call
    method: (identifier) @call arguments: (argument_list) @accessors)))
  (#match? @call "^attr_(reader|writer|accessor)$"))
((class name: (_) @owner
  body: (body_statement (singleton_class body: (body_statement (call
    method: (identifier) @call arguments: (argument_list) @accessors)))))
  (#match? @call "^attr_(reader|writer|accessor)$"))
; `private attr_reader :x`
((_ name: [(constant) (scope_resolution)] @owner
  body: (body_statement (call arguments: (argument_list (call
    method: (identifier) @call arguments: (argument_list) @accessors)))))
  (#match? @call "^attr_(reader|writer|accessor)$"))
(class name: (_) @owner body: (body_statement (assignment left: (constant) @attribute)))
(class name: (_) @owner body: (body_statement (singleton_method name: (_) @attribute)))
(class name: (_) @owner
  body: (body_statement (singleton_class body: (body_statement (method name: (_) @attribute)))))

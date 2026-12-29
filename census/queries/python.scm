; What census.py reads in a Python file, by capture name:
; @declared a class; @owner with its @method and @params, @field or @base; @symbol a module function;
; @code with its @value, a module constant holding an error code.

(class_definition name: (identifier) @declared)

(class_definition name: (identifier) @owner
  body: (block (function_definition name: (identifier) @method parameters: (_) @params)))
(class_definition name: (identifier) @owner
  body: (block (decorated_definition
    definition: (function_definition name: (identifier) @method parameters: (_) @params))))

(class_definition name: (identifier) @owner
  body: (block (expression_statement (assignment left: (identifier) @field type: (type)))))

(class_definition name: (identifier) @owner
  superclasses: (argument_list [(identifier) (attribute) (subscript) (call)] @base))

((module (expression_statement
  (assignment left: (identifier) @code right: (string (string_content) @value))))
  ; Upper-case names are the constants.
  (#match? @code "^[^a-z]*[A-Z][^a-z]*$"))

(module (function_definition name: (identifier) @symbol))
(module (decorated_definition definition: (function_definition name: (identifier) @symbol)))

; A client member that is no method and no field of an options type.
(class_definition name: (identifier) @owner
  body: (block (expression_statement (assignment left: (identifier) @attribute))))
; `self.x = ...`, at any depth: census.py finds the class.
((assignment left: [
  (attribute object: (identifier) @receiver attribute: (identifier) @attribute)
  (pattern_list (attribute object: (identifier) @receiver attribute: (identifier) @attribute))
])
  (#eq? @receiver "self"))
